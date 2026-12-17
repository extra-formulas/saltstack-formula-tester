#!python
"""Platform handlers.

A handler acts on one platform with one Salt version for one architecture: it makes sure the image exists, with Salt installed, and starts disposable instances from it. Handlers receive explicit, already decided values; they don't look anything up and they don't apply defaults. The factory in :mod:`saltstack_formula_tester.catalog` decides those values and picks the handler class.

Container images are prepared once per session: the first time a session needs an image, it's built if missing, rebuilt from scratch if it has grown too much, and otherwise updated in place (an upgrade run on top of it). From then on the session uses that exact image, by ID, so nothing changes under it. Sessions that share an ID (like the workers of one pytest-xdist run) share the preparation.

Started containers are disposable: each one runs systemd as PID 1, gets files copied in, runs Salt locally (masterless) and is removed afterwards.

Everything the harness creates carries its labels, so :func:`purge_builds` can remove it all, and nothing else.

The VM handler is not implemented yet.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
from fcntl import LOCK_EX, flock
from functools import cache
from hashlib import sha256
from json import JSONDecodeError, dumps, loads
from logging import getLogger
from os import environ
from pathlib import Path
from re import findall, fullmatch, sub
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4

from .engine import SYSTEMD_RUN_OPTIONS, EngineError, detect_engine

BOOTED_STATES = ('running', 'degraded')
DEFAULT_WAIT_TIMEOUT = 60
FILE_ROOT = '/srv/salt'
IMAGE_NAMESPACE = 'localhost/saltstack-formula-tester'
LABEL_PREFIX = 'saltstack-formula-tester'
LOGGER = getLogger(__name__)
MAX_LAYERS = 100
MAX_SIZE_GROWTH = 1.5
SALT_CALL = ['salt-call', '--local', '--out=json', '--retcode-passthrough']
SESSION_ENVIRONMENT = 'SALTSTACK_FORMULA_TESTER_SESSION'
SESSION_IMAGES = {}
UPGRADE_SCRIPT = '/opt/saltstack-formula-tester/upgrade'

BASELINE_SIZE_LABEL = f'{LABEL_PREFIX}.baseline-size'
DEFINITION_LABEL = f'{LABEL_PREFIX}.definition-sha256'
OSFINGER_LABEL = f'{LABEL_PREFIX}.osfinger'
SESSION_LABEL = f'{LABEL_PREFIX}.session'


@cache
def session_id():
	"""The ID of the current session.

	Taken from ``SALTSTACK_FORMULA_TESTER_SESSION`` if set, otherwise from pytest-xdist's run ID (shared by all workers of one run), otherwise generated for this process.

	:returns: the session ID
	:rtype: str
	"""

	return environ.get(SESSION_ENVIRONMENT) or environ.get('PYTEST_XDIST_TESTRUNUID') or uuid4().hex


def lock_path(reference):
	"""The lock file of an image reference.

	Lock files live in the user's cache directory (``$XDG_CACHE_HOME``, or ``~/.cache``), under ``saltstack-formula-tester/locks``.

	:param reference: the image reference
	:type reference: str
	:returns: the path of its lock file (which may not exist yet)
	:rtype: pathlib.Path
	"""

	lock_dir = Path(environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'saltstack-formula-tester' / 'locks'
	return lock_dir / (sub(r'[^A-Za-z0-9._-]', '_', reference) + '.lock')


@contextmanager
def image_lock(reference):
	"""Hold an exclusive lock on an image reference, across processes.

	:param reference: the image reference to lock
	:type reference: str
	"""

	path = lock_path(reference)
	path.parent.mkdir(parents=True, exist_ok=True)
	with path.open('w') as lock_fd:
		flock(lock_fd, LOCK_EX)
		yield


def purge_builds(osfinger=None, force=False):
	"""Remove what the harness created: its containers, its images and their lock files.

	Only what carries the harness's labels is touched; base images pulled to build from, and anything else on the host, stay. Containers go first, since a container keeps its image. A running container is left alone unless ``force`` is given, and so is its image. Each image is removed under its lock, so an image another process is preparing is removed after that, not in the middle of it; don't purge while tests are running, though, since a session keeps using the images it prepared.

	:param osfinger: only purge this platform (its canonical osfinger, like ``Rocky Linux-9``); all platforms if not given
	:type osfinger: str or None
	:param force: also stop and remove running containers
	:type force: bool
	:returns: the IDs of the containers removed, the references of the images removed (an untagged image by its ID), and those kept
	:rtype: dict
	"""

	engine = detect_engine()
	label = OSFINGER_LABEL if osfinger is None else f'{OSFINGER_LABEL}={osfinger}'
	result = {'containers_removed': [], 'containers_kept': [], 'images_removed': [], 'images_kept': []}
	for container, running in engine.containers(label).items():
		if running and not force:
			LOGGER.warning('Keeping running container %s (use force to remove it)', container)
			result['containers_kept'].append(container)
		elif engine.remove_container(container):
			result['containers_removed'].append(container)
		else:
			result['containers_kept'].append(container)
	for image, references in engine.images(label).items():
		if not references:
			result['images_removed' if engine.remove_image(image) else 'images_kept'].append(image)
			continue
		for reference in references:
			with image_lock(reference):
				removed = engine.remove_image(reference)
				if removed:
					lock_path(reference).unlink(missing_ok=True)
			result['images_removed' if removed else 'images_kept'].append(reference)
	return result


def image_name(osfinger):
	"""Turn an osfinger into a valid image name component.

	The name is lowercased and spaces become underscores. Any other run of characters that OCI names don't allow (anything but lowercase letters, digits, ``.``, ``_``, ``__`` and runs of ``-``) becomes a single ``-``, and separators are trimmed from both ends. So ``Rocky Linux-9`` becomes ``rocky_linux-9`` and ``Pop!_OS-22.04`` becomes ``pop-os-22.04``.

	:param osfinger: the osfinger
	:type osfinger: str
	:returns: the image name component
	:rtype: str
	:raises ValueError: if nothing usable is left
	"""

	parts = findall(r'[a-z0-9]+|[^a-z0-9]+', osfinger.lower().replace(' ', '_'))
	components = []
	for part in parts:
		if fullmatch(r'[a-z0-9]+|-+|_{1,2}|\.', part):
			components.append(part)
		else:
			components.append('-')
	name = ''.join(components).strip('._-')
	if not name:
		raise ValueError(f'osfinger {osfinger!r} has nothing usable for an image name')
	return name


def definition_digest(directory):
	"""Hash every file in a definition directory, so a change to any of them shows up.

	:param directory: the directory to hash
	:type directory: pathlib.Path
	:returns: the SHA-256 hex digest over the relative paths and contents of all files
	:rtype: str
	"""

	digest = sha256()
	for path in sorted(entry for entry in directory.rglob('*') if entry.is_file()):
		digest.update(str(path.relative_to(directory)).encode())
		digest.update(b'\0')
		digest.update(path.read_bytes())
		digest.update(b'\0')
	return digest.hexdigest()


class Handler:
	"""Common base for the platform handlers.

	:param osfinger: the canonical osfinger of the platform
	:type osfinger: str
	:param definition: the definition that produces the platform: a Containerfile, or a VM definition directory
	:type definition: pathlib.Path
	:param salt_version: the Salt version to install, as requested: a major version (``'3008'``, meaning its latest release) or an exact release (``'3008.6'``)
	:type salt_version: str
	:param arch: the architecture, in OCI terms (``amd64``, ``arm64``)
	:type arch: str
	"""

	KIND = None

	def __init__(self, osfinger, definition, salt_version, arch):
		"""Magic initialization method."""

		self.osfinger = osfinger
		self.definition = definition
		self.salt_version = salt_version
		self.arch = arch

	def __eq__(self, other):
		"""Magic equality method."""

		if type(self) is not type(other):
			return NotImplemented
		return self._key() == other._key()

	def __hash__(self):
		"""Magic hash method."""

		return hash(self._key())

	def __repr__(self):
		"""Magic representation method."""

		return f'{type(self).__name__}(osfinger={self.osfinger!r}, salt_version={self.salt_version!r}, arch={self.arch!r})'

	def _key(self):
		"""The values that identify this handler.

		:returns: the identifying values
		:rtype: tuple
		"""

		return (self.osfinger, str(self.definition), self.salt_version, self.arch)

	def image(self):
		"""Make sure the image exists, with Salt installed.

		:raises NotImplementedError: not implemented yet
		"""

		raise NotImplementedError(f'{type(self).__name__}.image() is not implemented yet')

	def start(self):
		"""Start a disposable instance from the image.

		:raises NotImplementedError: not implemented yet
		"""

		raise NotImplementedError(f'{type(self).__name__}.start() is not implemented yet')


class ContainerHandler(Handler):
	"""Handler for platforms run as OCI containers (Podman by default, or Docker).

	:param engine: the container engine to use; ``None`` means the one detected on this host, found the first time it's needed
	:type engine: saltstack_formula_tester.catalog.engine.ContainerEngine or None

	The other parameters are those of :class:`Handler`.
	"""

	KIND = 'container'

	def __init__(self, osfinger, definition, salt_version, arch, engine=None):
		"""Magic initialization method."""

		super().__init__(osfinger, definition, salt_version, arch)
		self._engine = engine

	@property
	def image_reference(self):
		"""The name and tag of this handler's image.

		:returns: like ``localhost/saltstack-formula-tester/rocky_linux-9:salt-3008-amd64``
		:rtype: str
		"""

		return f'{IMAGE_NAMESPACE}/{image_name(self.osfinger)}:salt-{self.salt_version}-{self.arch}'

	def build(self):
		"""Build the image from scratch, pulling a fresh base image.

		The platform's Containerfile gets ``SALT_VERSION`` and ``TARGETARCH`` (the architecture, as in ``linux/<arch>``) as build arguments and its own directory as the build context. ``TARGETARCH`` is passed explicitly because only BuildKit and Podman set it on their own: Docker's classic builder leaves it empty, which breaks a ``FROM`` that names an architecture-specific tag. The image is labelled with what produced it, and it must provide the upgrade script (:data:`UPGRADE_SCRIPT`) that in-place updates rely on.

		:returns: the ID of the new image
		:rtype: str
		:raises saltstack_formula_tester.catalog.engine.EngineError: if the build fails, or the image lacks the upgrade script
		"""

		context = self.definition.parent
		labels = {
			OSFINGER_LABEL: self.osfinger,
			f'{LABEL_PREFIX}.salt-version': self.salt_version,
			f'{LABEL_PREFIX}.arch': self.arch,
			DEFINITION_LABEL: definition_digest(context),
			f'{LABEL_PREFIX}.built-at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
			SESSION_LABEL: session_id(),
		}
		build_parameters = {
			'context': context,
			'containerfile': self.definition,
			'reference': self.image_reference,
			'build_args': {'SALT_VERSION': self.salt_version, 'TARGETARCH': self.arch},
			'labels': labels,
			'platform': f'linux/{self.arch}',
		}
		image_id = self.engine.build(**build_parameters)
		try:
			self.engine.call(['run', '--rm', image_id, 'test', '-x', UPGRADE_SCRIPT])
		except EngineError as error:
			raise EngineError(f'{self.osfinger}: the image built from {self.definition} has no executable {UPGRADE_SCRIPT}') from error
		return image_id

	def image(self):
		"""Prepare the image for this session and return its ID.

		The first call in a session decides, under a lock shared with other processes:

		- no image: build it;
		- an image already prepared by this session (another process of it got there first): use it;
		- built from a platform directory that has changed since, more than :data:`MAX_LAYERS` layers, or grown past :data:`MAX_SIZE_GROWTH` times its original size: rebuild it from scratch;
		- otherwise: update it in place.

		If refreshing an existing image fails (no network, a broken mirror), the existing image is used as is, with a warning: a possibly stale image beats no test run. Only a missing image that can't be built is an error.

		Later calls in the same process return the same ID without asking the engine.

		:returns: the image ID
		:rtype: str
		:raises saltstack_formula_tester.catalog.engine.EngineError: if a needed build fails
		"""

		key = (self.engine.name, self.engine.command, self.image_reference)
		if key in SESSION_IMAGES:
			return SESSION_IMAGES[key]
		with image_lock(self.image_reference):
			current_id = self.engine.image_id(self.image_reference)
			if current_id is None:
				image_id = self.build()
			else:
				details = self.engine.image_details(current_id)
				labels = details.get('Config', {}).get('Labels') or {}
				try:
					if labels.get(SESSION_LABEL) == session_id():
						image_id = current_id
					elif self.needs_rebuild(details):
						image_id = self.build()
					else:
						image_id = self.update(details)
				except EngineError as error:
					LOGGER.warning('Unable to refresh %s, using the existing image as is: %s', self.image_reference, error)
					image_id = current_id
				if image_id != current_id:
					self.engine.remove_image(current_id)
			if image_id != current_id:
				self.remove_intermediates(image_id)
		SESSION_IMAGES[key] = image_id
		return image_id

	def remove_intermediates(self, image_id):
		"""Remove the untagged images left behind by the build steps of an image.

		Some builders (like Docker's classic builder) keep an image for every build step. They're only cache, and once the image they led to is replaced they'd linger as unnamed images. Tagged images are never removed, and an image still in use stays. This is a clean-up: it never fails, and images already gone (removing one can take its untagged parents along) are skipped.

		:param image_id: the ID of the image just built
		:type image_id: str
		"""

		try:
			history = self.engine.image_history(image_id)
		except EngineError as error:
			LOGGER.debug('Not cleaning up after %s: %s', image_id, error)
			return
		for intermediate_id in history[1:]:
			try:
				details = self.engine.image_details(intermediate_id)
			except EngineError:
				continue
			if not details.get('RepoTags'):
				self.engine.remove_image(intermediate_id)

	def needs_rebuild(self, details):
		"""Whether an image should be rebuilt from scratch instead of updated.

		:param details: the image's details, from the engine
		:type details: dict
		:returns: ``True`` if the platform directory changed since the image was built (or the image doesn't say what it was built from), it has more than :data:`MAX_LAYERS` layers, or it is larger than :data:`MAX_SIZE_GROWTH` times its original size
		:rtype: bool
		"""

		labels = details.get('Config', {}).get('Labels') or {}
		if labels.get(DEFINITION_LABEL) != definition_digest(self.definition.parent):
			return True
		size = int(details['Size'])
		baseline = int(labels.get(BASELINE_SIZE_LABEL, size))
		layers = len(details['RootFS']['Layers'])
		return layers > MAX_LAYERS or size > baseline * MAX_SIZE_GROWTH

	def update(self, details):
		"""Update the image in place: run the platform's upgrade script on top of it.

		The update is a generated Containerfile (``FROM`` the current image, then the upgrade script), built without pulling and without cache, under the same reference. The first update records the original image's size as the baseline; later updates inherit it.

		:param details: the current image's details, from the engine
		:type details: dict
		:returns: the ID of the updated image
		:rtype: str
		:raises saltstack_formula_tester.catalog.engine.EngineError: if the update fails
		"""

		labels = {
			f'{LABEL_PREFIX}.updated-at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
			SESSION_LABEL: session_id(),
		}
		current_labels = details.get('Config', {}).get('Labels') or {}
		if BASELINE_SIZE_LABEL not in current_labels:
			labels[BASELINE_SIZE_LABEL] = str(details['Size'])
		with TemporaryDirectory() as context:
			containerfile = Path(context) / 'Containerfile'
			containerfile.write_text(f'FROM {self.image_reference}\nRUN {UPGRADE_SCRIPT}\n')
			build_parameters = {
				'context': Path(context),
				'containerfile': containerfile,
				'reference': self.image_reference,
				'build_args': {},
				'labels': labels,
				'platform': f'linux/{self.arch}',
				'pull': False,
				'use_cache': False,
			}
			return self.engine.build(**build_parameters)

	def start(self, wait_timeout=DEFAULT_WAIT_TIMEOUT):
		"""Start a disposable container from this session's image, and wait for systemd to be up.

		Use the result as a context manager, so the container is removed however the block ends::

			with handler.start() as container:
				container.put_files(formula_dir, '/srv/salt/bind')
				result = container.salt_call(['state.apply', 'bind'])

		:param wait_timeout: seconds to wait for systemd to finish booting
		:type wait_timeout: int or float
		:returns: the running container
		:rtype: Container
		:raises saltstack_formula_tester.catalog.engine.EngineError: if the image can't be prepared, the container doesn't start, or systemd doesn't come up in time
		"""

		image_id = self.image()
		name = f'{LABEL_PREFIX}-{image_name(self.osfinger)}-{uuid4().hex[:12]}'
		arguments = ['run', '--detach', '--name', name, '--hostname', image_name(self.osfinger).replace('.', '-').replace('_', '-'), '--label', f'{SESSION_LABEL}={session_id()}'] + SYSTEMD_RUN_OPTIONS[self.engine.name] + [image_id]
		self.engine.call(arguments)
		container = Container(self.engine, name)
		try:
			container.wait_for_systemd(wait_timeout)
		except BaseException:
			container.remove()
			raise
		return container

	@property
	def engine(self):
		"""The container engine this handler uses.

		:returns: the explicit engine, or the one detected on this host
		:rtype: saltstack_formula_tester.catalog.engine.ContainerEngine
		:raises saltstack_formula_tester.catalog.engine.EngineError: if detection finds no usable engine
		"""

		if self._engine is None:
			self._engine = detect_engine()
		return self._engine


class Container:
	"""A running, disposable container, as returned by :meth:`ContainerHandler.start`.

	It's a context manager: leaving the ``with`` block removes the container.

	:param engine: the engine running the container
	:type engine: saltstack_formula_tester.catalog.engine.ContainerEngine
	:param name: the container's name
	:type name: str
	"""

	def __init__(self, engine, name):
		"""Magic initialization method."""

		self.engine = engine
		self.name = name

	def __enter__(self):
		"""Magic context manager entry method."""

		return self

	def __exit__(self, exc_type, exc_value, traceback):
		"""Magic context manager exit method."""

		self.remove()
		return False

	def __repr__(self):
		"""Magic representation method."""

		return f'{type(self).__name__}(name={self.name!r})'

	def apply_formula(self, formula, pillar=None, test=False, state=None):
		"""Install a formula and apply it: :meth:`install_formula`, then :meth:`apply_state`.

		:param formula: the formula's directory (the root of its repository)
		:type formula: pathlib.Path or str
		:param pillar: the pillar to apply it with
		:type pillar: dict or None
		:param test: whether to only report what would change (``test=True``)
		:type test: bool
		:param state: the state to apply; the formula's module, if it has only one
		:type state: str or None
		:returns: the result of :meth:`salt_call`
		:rtype: dict
		:raises ValueError: if no state is given and the formula has several modules
		"""

		modules = self.install_formula(formula)
		if state is None:
			if len(modules) != 1:
				raise ValueError(f'{formula} has several modules ({", ".join(modules)}); say which state to apply')
			state = modules[0]
		return self.apply_state(state, pillar=pillar, test=test)

	def apply_state(self, state, pillar=None, test=False):
		"""Apply a state, masterless, with an inline pillar.

		The pillar is given on the command line (``pillar=<JSON>``), so each call brings its own and no pillar files or top file are involved.

		:param state: the state to apply, like ``bind`` or ``bind.config``
		:type state: str
		:param pillar: the pillar to apply it with
		:type pillar: dict or None
		:param test: whether to only report what would change (``test=True``)
		:type test: bool
		:returns: the result of :meth:`salt_call`; its ``return`` holds the state results, by state key (or the render errors, as a list)
		:rtype: dict
		"""

		arguments = ['state.apply', state]
		if pillar is not None:
			arguments.append(f'pillar={dumps(pillar)}')
		if test:
			arguments.append('test=True')
		return self.salt_call(arguments)

	def install_formula(self, formula):
		"""Copy a formula into the container's file root and sync its custom modules.

		A formula follows the usual layout: a top-level directory per module (holding an ``init.sls``), and optional ``_modules``, ``_states`` and other ``_<type>`` directories of custom Salt modules. Each of those goes to :data:`FILE_ROOT` under its own name; anything else in the repository (documentation, tests, CI files) stays out. Custom modules are then synced (``saltutil.sync_all``), so a module that doesn't load fails here, not halfway through a state run.

		:param formula: the formula's directory (the root of its repository)
		:type formula: pathlib.Path or str
		:returns: the names of the formula's modules
		:rtype: list
		:raises ValueError: if the directory holds no module
		:raises saltstack_formula_tester.catalog.engine.EngineError: if copying or syncing fails
		"""

		formula = Path(formula)
		modules = []
		directories = []
		for entry in sorted(formula.iterdir()):
			if not entry.is_dir() or entry.name == '__pycache__':
				continue
			if entry.name.startswith('_'):
				directories.append(entry)
			elif (entry / 'init.sls').is_file():
				directories.append(entry)
				modules.append(entry.name)
		if not modules:
			raise ValueError(f'{formula} has no formula module (a top-level directory with an init.sls)')
		for directory in directories:
			self.put_files(directory, f'{FILE_ROOT}/{directory.name}')
		sync = self.salt_call(['saltutil.sync_all'])
		if sync['retcode']:
			raise EngineError(f'syncing the custom modules of {formula} failed: {sync["stderr"].strip() or sync["stdout"].strip()}')
		return modules

	def put_files(self, source, destination):
		"""Copy a local file or directory into the container.

		A directory's contents end up in ``destination``; a file is copied as ``destination``. Missing parent directories are created.

		:param source: the local file or directory
		:type source: pathlib.Path or str
		:param destination: the absolute path in the container
		:type destination: str
		:raises FileNotFoundError: if the source doesn't exist
		:raises saltstack_formula_tester.catalog.engine.EngineError: if the copy fails
		"""

		source = Path(source)
		if source.is_dir():
			self.engine.call(['exec', self.name, 'mkdir', '-p', destination])
			self.engine.call(['cp', f'{source}/.', f'{self.name}:{destination}'])
		elif source.exists():
			self.engine.call(['exec', self.name, 'mkdir', '-p', str(Path(destination).parent)])
			self.engine.call(['cp', str(source), f'{self.name}:{destination}'])
		else:
			raise FileNotFoundError(f'no such file or directory: {source}')

	def remove(self):
		"""Remove the container, stopping it if needed. Removing it twice is harmless."""

		self.engine.execute(['rm', '--force', '--volumes', self.name])

	def run(self, command, input_text=None):
		"""Run a command in the container, as root.

		:param command: the command and its arguments
		:type command: list
		:param input_text: text sent to the command's standard input
		:type input_text: str or None
		:returns: the finished process, with ``returncode``, ``stdout`` and ``stderr``; a failing command is not an error here
		:rtype: subprocess.CompletedProcess
		:raises saltstack_formula_tester.catalog.engine.EngineError: if the engine can't be run at all
		"""

		arguments = ['exec']
		if input_text is not None:
			arguments.append('--interactive')
		arguments += [self.name] + list(command)
		return self.engine.execute(arguments, input_text=input_text)

	def salt_call(self, arguments):
		"""Run ``salt-call`` masterless in the container.

		It runs with ``--local --out=json --retcode-passthrough``, so the states and pillar are read from the minion's default roots (``/srv/salt`` and ``/srv/pillar``) and the exit status reflects failures.

		:param arguments: what follows ``salt-call``, like ``['state.apply', 'bind']``
		:type arguments: list
		:returns: ``retcode`` (the exit status), ``return`` (the parsed result, or ``None`` if the output wasn't JSON), ``stdout`` and ``stderr``
		:rtype: dict
		"""

		result = self.run(SALT_CALL + list(arguments))
		try:
			parsed = loads(result.stdout)
		except JSONDecodeError:
			parsed = None
		if isinstance(parsed, dict) and 'local' in parsed:
			parsed = parsed['local']
		return {
			'retcode': result.returncode,
			'return': parsed,
			'stdout': result.stdout,
			'stderr': result.stderr,
		}

	def wait_for_systemd(self, timeout):
		"""Wait until systemd has finished booting.

		Booting is done when ``systemctl is-system-running`` reports ``running``, or ``degraded`` (some unit failed, which a container often has and the tests can check themselves).

		:param timeout: seconds to wait
		:type timeout: int or float
		:raises saltstack_formula_tester.catalog.engine.EngineError: if the container stopped, or systemd isn't up in time
		"""

		deadline = monotonic() + timeout
		state = 'unknown'
		while monotonic() < deadline:
			state = self.run(['systemctl', 'is-system-running']).stdout.strip() or 'unknown'
			if state in BOOTED_STATES:
				return
			if self.engine.call(['container', 'inspect', '--format', '{{.State.Running}}', self.name]).strip() != 'true':
				logs = self.engine.execute(['logs', '--tail', '20', self.name])
				raise EngineError(f'container {self.name} stopped while booting: {(logs.stdout + logs.stderr).strip()}')
			sleep(0.5)
		raise EngineError(f'systemd in container {self.name} not up after {timeout} seconds (state: {state})')


class VMHandler(Handler):
	"""Handler for platforms run as libvirt/KVM virtual machines."""

	KIND = 'vm'
