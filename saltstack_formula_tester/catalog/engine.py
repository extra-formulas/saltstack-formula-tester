#!python
"""Container engines.

The container handler drives an engine through its command line. Podman and Docker are supported; their command lines are nearly identical, so a single class covers both and the few differences are keyed on the engine's name.

Engines are detected in a fixed order (Podman first, then Docker), so the same host keeps getting the same engine as long as its installed software doesn't change. An engine is identified by what its command reports, not by the command's name: a ``docker`` command that is really Podman (like the ``podman-docker`` package provides) counts as Podman.
"""

from functools import cache
from json import JSONDecodeError, loads
from logging import getLogger
from re import fullmatch
from shutil import which
from subprocess import PIPE, run

ENGINE_COMMANDS = ('podman', 'docker')
ENGINE_NAMES = ('docker', 'podman')
BUILD_STEP_PATTERN = r'\s*-+>\s+([0-9a-f]{12,64})\s*'
BUILD_CACHE_PATTERN = r'\s*-+>\s+Using cache\b.*'
ERROR_TAIL_LINES = 30
LOGGER = getLogger(__name__)
PULL_FLAGS = {
	('docker', False): [],
	('docker', True): ['--pull'],
	('podman', False): ['--pull=never'],
	('podman', True): ['--pull=always'],
}
SYSTEMD_RUN_OPTIONS = {
	'docker': ['--cgroupns=host', '--volume', '/sys/fs/cgroup:/sys/fs/cgroup:rw', '--tmpfs', '/run', '--tmpfs', '/run/lock', '--tmpfs', '/tmp'],
	'podman': ['--systemd=always'],
}


class EngineError(RuntimeError):
	"""A container engine is missing, unusable, or a command failed."""


class ContainerEngine:
	"""A container engine, driven through its command line.

	:param name: which engine this is: ``'podman'`` or ``'docker'``
	:type name: str
	:param command: the executable to run
	:type command: str
	"""

	def __init__(self, name, command):
		"""Magic initialization method."""

		if name not in ENGINE_NAMES:
			raise ValueError(f'unknown engine {name!r}; valid engines: {", ".join(ENGINE_NAMES)}')
		self.name = name
		self.command = command

	def __eq__(self, other):
		"""Magic equality method."""

		if type(self) is not type(other):
			return NotImplemented
		return (self.name, self.command) == (other.name, other.command)

	def __hash__(self):
		"""Magic hash method."""

		return hash((self.name, self.command))

	def __repr__(self):
		"""Magic representation method."""

		return f'{type(self).__name__}(name={self.name!r}, command={self.command!r})'

	def call(self, arguments, input_text=None):
		"""Run the engine's command line.

		:param arguments: the arguments, after the command itself
		:type arguments: list
		:param input_text: text sent to the command's standard input
		:type input_text: str or None
		:returns: the command's standard output
		:rtype: str
		:raises EngineError: if the command can't be run or exits with an error
		"""

		result = self.execute(arguments, input_text=input_text)
		if result.returncode:
			details = result.stderr.strip() or result.stdout.strip() or f'exit status {result.returncode}'
			details = '\n'.join(details.splitlines()[-ERROR_TAIL_LINES:])
			raise EngineError(f'{self.name} {" ".join(arguments)}: {details}')
		return result.stdout

	def execute(self, arguments, input_text=None):
		"""Run the engine's command line, whatever its exit status.

		:param arguments: the arguments, after the command itself
		:type arguments: list
		:param input_text: text sent to the command's standard input
		:type input_text: str or None
		:returns: the finished process, with ``returncode``, ``stdout`` and ``stderr``
		:rtype: subprocess.CompletedProcess
		:raises EngineError: if the command can't be run at all
		"""

		command_line = [self.command] + list(arguments)
		try:
			return run(command_line, input=input_text, stdout=PIPE, stderr=PIPE, text=True)
		except OSError as error:
			raise EngineError(f'{self.name}: unable to run {self.command}: {error}') from error

	def call_json(self, arguments, input_text=None):
		"""Run the engine's command line and parse its output as JSON.

		:param arguments: the arguments, after the command itself
		:type arguments: list
		:param input_text: text sent to the command's standard input
		:type input_text: str or None
		:returns: the parsed output
		:rtype: dict or list
		:raises EngineError: if the command fails or its output isn't JSON
		"""

		output = self.call(arguments, input_text=input_text)
		try:
			return loads(output)
		except JSONDecodeError as error:
			raise EngineError(f'{self.name} {" ".join(arguments)}: output is not JSON: {error}') from error

	def build(self, context, containerfile, reference, build_args, labels, platform, pull=True, use_cache=True):
		"""Build an image.

		:param context: the build context directory
		:type context: pathlib.Path
		:param containerfile: the Containerfile to build
		:type containerfile: pathlib.Path
		:param reference: the name and tag of the resulting image
		:type reference: str
		:param build_args: build arguments, by name
		:type build_args: dict
		:param labels: labels to set on the image, by name
		:type labels: dict
		:param platform: the target platform, like ``linux/amd64``
		:type platform: str
		:param pull: whether to pull a fresh base image first; without it, a local base image is used as is
		:type pull: bool
		:param use_cache: whether the engine may reuse cached build steps
		:type use_cache: bool
		Build containers are removed even when a step fails (``--force-rm``). A failed build can still leave the images of the steps that succeeded: builders like Docker's classic one keep an image per step, and only the final image gets the labels. Those are read from the build's output and removed, as long as nothing else holds them (see :meth:`remove_untagged`).

		:returns: the ID of the new image
		:rtype: str
		:raises EngineError: if the build fails
		"""

		arguments = ['build', '--force-rm'] + PULL_FLAGS[(self.name, pull)] + ['--platform', platform, '--file', str(containerfile), '--tag', reference]
		if not use_cache:
			arguments.append('--no-cache')
		for name, value in build_args.items():
			arguments += ['--build-arg', f'{name}={value}']
		for name, value in labels.items():
			arguments += ['--label', f'{name}={value}']
		arguments.append(str(context))
		LOGGER.info('Building %s with %s; this can take a few minutes', reference, self.name)
		result = self.execute(arguments)
		if result.returncode:
			self.remove_untagged(self.build_step_images(result.stdout))
			details = result.stderr.strip() or result.stdout.strip() or f'exit status {result.returncode}'
			details = '\n'.join(details.splitlines()[-ERROR_TAIL_LINES:])
			raise EngineError(f'{self.name} build of {reference}: {details}')
		image_id = self.image_id(reference)
		if image_id is None:
			raise EngineError(f'{self.name} reported a successful build, but {reference} is missing')
		return image_id

	@staticmethod
	def build_step_images(output):
		"""Find the images a build created for its steps, in its output.

		Docker's classic builder reports each step's image as `` ---> <id>``, Podman as ``--> <id>``. A step answered from the cache reports its image too, right after a ``Using cache`` line; those images existed before the build, so they're left out.

		:param output: the build's standard output
		:type output: str
		:returns: the step images' IDs, in build order
		:rtype: list
		"""

		images = []
		cached = False
		for line in output.splitlines():
			if fullmatch(BUILD_CACHE_PATTERN, line):
				cached = True
				continue
			match = fullmatch(BUILD_STEP_PATTERN, line)
			if match is None:
				continue
			if not cached:
				images.append(match.group(1))
			cached = False
		return images

	def containers(self, label):
		"""List the containers, running or not, that carry a label.

		A container carries its image's labels too, so this finds every container started from a labelled image.

		:param label: a label name, or ``name=value``
		:type label: str
		:returns: the IDs of the containers, mapped to whether each one is running
		:rtype: dict
		"""

		output = self.call(['ps', '--all', '--no-trunc', '--filter', f'label={label}', '--format', '{{.ID}} {{.State}}'])
		containers = {}
		for line in output.splitlines():
			fields = line.split()
			if fields:
				containers[fields[0]] = fields[1:2] == ['running']
		return containers

	def images(self, label):
		"""List the images that carry a label, with their references.

		:param label: a label name, or ``name=value``
		:type label: str
		:returns: the IDs of the images, mapped to the list of their references (empty for an untagged image)
		:rtype: dict
		"""

		output = self.call(['image', 'ls', '--no-trunc', '--filter', f'label={label}', '--format', '{{.ID}} {{.Repository}}:{{.Tag}}'])
		images = {}
		for line in output.splitlines():
			fields = line.split()
			if not fields:
				continue
			references = images.setdefault(fields[0], [])
			if len(fields) > 1 and '<none>' not in fields[1]:
				references.append(fields[1])
		return images

	def image_details(self, image):
		"""Get an image's details, as the engine reports them.

		:param image: an image ID or reference
		:type image: str
		:returns: the engine's description of the image; ``Size``, ``RootFS.Layers`` and ``Config.Labels`` are what this package uses
		:rtype: dict
		:raises EngineError: if there's no such image
		"""

		return self.call_json(['image', 'inspect', image])[0]

	def image_history(self, image):
		"""List the images an image was built through, newest first.

		:param image: an image ID or reference
		:type image: str
		:returns: the IDs of the image and of the intermediate images still present; steps whose image is gone are left out
		:rtype: list
		"""

		return [entry for entry in self.call(['image', 'history', '--quiet', '--no-trunc', image]).split() if entry != '<missing>']

	def image_id(self, reference):
		"""Find the image a reference points to.

		:param reference: an image name and tag
		:type reference: str
		:returns: the image ID, or ``None`` if there's no such image
		:rtype: str or None
		"""

		output = self.call(['image', 'ls', '--quiet', '--no-trunc', reference]).split()
		if output:
			return output[0]
		return None

	def remove_image(self, image):
		"""Remove an image, if the engine allows it.

		Removal is a clean-up: an image that's still in use (by a container, or as the parent of another image) stays, and that's not an error.

		:param image: an image ID or reference
		:type image: str
		:returns: whether the image was removed
		:rtype: bool
		"""

		try:
			self.call(['image', 'rm', image])
		except EngineError as error:
			LOGGER.debug('Keeping image %s: %s', image, error)
			return False
		return True

	def remove_container(self, container):
		"""Remove a container, stopping it first if it's running.

		This is a clean-up: a failure is logged, not raised.

		:param container: a container ID or name
		:type container: str
		:returns: whether the container was removed
		:rtype: bool
		"""

		try:
			self.call(['rm', '--force', '--volumes', container])
		except EngineError as error:
			LOGGER.warning('Unable to remove container %s: %s', container, error)
			return False
		return True

	def remove_untagged(self, images):
		"""Remove the images of a list that have no reference, newest first.

		Tagged images are never removed: removing one by ID would delete it, references and all. An image still in use (by a container, or as the parent of another image) stays, as with :meth:`remove_image`, and images already gone (removing one can take its untagged parents along) are skipped.

		:param images: image IDs, oldest first
		:type images: list
		"""

		for image in reversed(images):
			try:
				details = self.image_details(image)
			except EngineError:
				continue
			if not details.get('RepoTags'):
				self.remove_image(image)

	def info(self):
		"""Get the engine's system information.

		This needs a working engine: for Docker, a running daemon the user may talk to; for Podman, a usable (possibly rootless) setup. It's what detection uses to tell a usable engine from an installed one.

		:returns: the engine's information, as the engine reports it
		:rtype: dict
		:raises EngineError: if the engine isn't usable
		"""

		return self.call_json(['info', '--format', '{{json .}}'])


@cache
def detect_engine():
	"""Find the first usable container engine, once.

	Each command in :data:`ENGINE_COMMANDS`, in order of preference, is looked up in ``PATH``, identified by its own ``--version`` report (so a ``docker`` command that is really Podman counts as Podman), and checked for usability (:meth:`ContainerEngine.info`). The first one that passes is returned. The result is cached, so the whole session uses the same engine; a failure isn't cached, so a later call tries again.

	:returns: the engine to use
	:rtype: ContainerEngine
	:raises EngineError: if no engine is usable; the message says why each one was rejected
	"""

	rejections = []
	for candidate in ENGINE_COMMANDS:
		command = which(candidate)
		if command is None:
			rejections.append(f'{candidate}: not found')
			continue
		try:
			version = run([command, '--version'], stdout=PIPE, stderr=PIPE, text=True)
		except OSError as error:
			rejections.append(f'{candidate}: unable to run {command}: {error}')
			continue
		words = version.stdout.split()
		name = words[0].lower() if words else ''
		if version.returncode or name not in ENGINE_NAMES:
			rejections.append(f'{candidate}: --version did not identify a known engine: {version.stdout.strip() or version.stderr.strip()!r}')
			continue
		engine = ContainerEngine(name, command)
		try:
			engine.info()
		except EngineError as error:
			rejections.append(f'{candidate}: {error}')
			continue
		LOGGER.info('Using container engine %s (%s)', engine.name, engine.command)
		return engine
	raise EngineError(f'no usable container engine ({"; ".join(rejections)})')
