#!python
"""Tests for cleaning up what the harness creates: failed builds and :func:`purge_builds`.

The real :class:`ContainerEngine` is used, with its command line answered from a script instead of run.
"""

from subprocess import CompletedProcess

from pytest import fixture, raises

from saltstack_formula_tester.catalog import handlers
from saltstack_formula_tester.catalog.engine import ContainerEngine, EngineError
from saltstack_formula_tester.catalog.handlers import OSFINGER_LABEL, image_lock, lock_path, purge_builds

DOCKER_FAILED_BUILD = '''Step 1/4 : FROM public.ecr.aws/docker/library/debian:13
 ---> 3cda3ca472ce
Step 2/4 : COPY upgrade /opt/saltstack-formula-tester/upgrade
 ---> Using cache
 ---> 0a0a0a0a0a0a
Step 3/4 : RUN echo one
 ---> Running in 0123456789ab
 ---> 7bbdc3b45e50
Step 4/4 : RUN false
 ---> Running in 1123456789ab
'''
PODMAN_BUILD = '''STEP 1/3: FROM quay.io/rockylinux/rockylinux:9
STEP 2/3: COPY upgrade /opt/saltstack-formula-tester/upgrade
--> Using cache 0b0b0b0b0b0b0b0b0b0b
--> 0b0b0b0b0b0b
STEP 3/3: RUN echo one
--> 1c1c1c1c1c1c
'''


class ScriptedContainerEngine(ContainerEngine):
	"""A real engine whose command lines are answered by a script, and recorded.

	:param answers: callable taking the argument list, returning ``(returncode, stdout, stderr)``
	:type answers: callable
	"""

	def __init__(self, answers, name='docker'):
		"""Magic initialization method."""

		super().__init__(name, f'/usr/bin/{name}')
		self.answers = answers
		self.commands = []

	def execute(self, arguments, input_text=None):
		"""Answer a command line from the script."""

		self.commands.append(list(arguments))
		returncode, stdout, stderr = self.answers(list(arguments))
		return CompletedProcess(arguments, returncode, stdout, stderr)


@fixture(autouse=True)
def isolated_locks(tmp_path, monkeypatch):
	"""Keep lock files in a temporary cache directory."""

	monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))


def build_parameters(tmp_path):
	"""The parameters of a small build."""

	return {
		'context': tmp_path,
		'containerfile': tmp_path / 'Containerfile',
		'reference': 'localhost/saltstack-formula-tester/debian-13:salt-3008-amd64',
		'build_args': {'SALT_VERSION': '3008'},
		'labels': {},
		'platform': 'linux/amd64',
	}


def test_build_step_images_docker():
	"""Docker's step images are found; cached steps and container IDs are not."""

	assert ContainerEngine.build_step_images(DOCKER_FAILED_BUILD) == ['3cda3ca472ce', '7bbdc3b45e50']


def test_build_step_images_podman():
	"""Podman's step images are found; cached steps are not."""

	assert ContainerEngine.build_step_images(PODMAN_BUILD) == ['1c1c1c1c1c1c']


def test_build_forces_container_removal(tmp_path):
	"""Builds ask the engine to remove step containers even when a step fails."""

	def answers(arguments):
		"""A successful build."""

		if arguments[:2] == ['image', 'ls']:
			return (0, 'sha256:new\n', '')
		return (0, '', '')

	engine = ScriptedContainerEngine(answers)
	assert engine.build(**build_parameters(tmp_path)) == 'sha256:new'
	assert engine.commands[0][:2] == ['build', '--force-rm']


def test_failed_build_removes_its_untagged_step_images(tmp_path):
	"""A failed build removes the step images it created, newest first, but never a tagged one."""

	inspected = {
		'3cda3ca472ce': '[{"RepoTags": ["public.ecr.aws/docker/library/debian:13"]}]',
		'7bbdc3b45e50': '[{"RepoTags": []}]',
	}

	def answers(arguments):
		"""A build that fails at its last step."""

		if arguments[0] == 'build':
			return (1, DOCKER_FAILED_BUILD, "The command '/bin/sh -c false' returned a non-zero code: 1\n")
		if arguments[:2] == ['image', 'inspect']:
			return (0, inspected[arguments[2]], '')
		return (0, '', '')

	engine = ScriptedContainerEngine(answers)
	with raises(EngineError, match='returned a non-zero code'):
		engine.build(**build_parameters(tmp_path))
	assert engine.commands[1:] == [['image', 'inspect', '7bbdc3b45e50'], ['image', 'rm', '7bbdc3b45e50'], ['image', 'inspect', '3cda3ca472ce']]


def test_containers_and_images_listing():
	"""Labelled containers and images are listed with their state and references."""

	def answers(arguments):
		"""Two containers, and images with two, one and no references."""

		if arguments[0] == 'ps':
			return (0, 'c1 running\nc2 exited\n', '')
		return (0, 'sha256:a localhost/x/one:t1\nsha256:a localhost/x/one:t2\nsha256:b localhost/x/two:t\nsha256:c <none>:<none>\n', '')

	engine = ScriptedContainerEngine(answers)
	assert engine.containers('some.label') == {'c1': True, 'c2': False}
	assert engine.images('some.label') == {'sha256:a': ['localhost/x/one:t1', 'localhost/x/one:t2'], 'sha256:b': ['localhost/x/two:t'], 'sha256:c': []}
	assert engine.commands[0][:5] == ['ps', '--all', '--no-trunc', '--filter', 'label=some.label']
	assert engine.commands[1][:5] == ['image', 'ls', '--no-trunc', '--filter', 'label=some.label']


def purge_engine(monkeypatch, image_rm_fails=()):
	"""A scripted engine with one running and one stopped harness container, a tagged image and an untagged one, used by purge_builds."""

	def answers(arguments):
		"""Answer the commands purge_builds runs."""

		if arguments[0] == 'ps':
			return (0, 'running1 running\nstopped1 exited\n', '')
		if arguments[:2] == ['image', 'ls']:
			return (0, 'sha256:a localhost/saltstack-formula-tester/rocky_linux-9:salt-3008-amd64\nsha256:b <none>:<none>\n', '')
		if arguments[:2] == ['image', 'rm'] and arguments[2] in image_rm_fails:
			return (1, '', 'image is being used by a running container\n')
		return (0, '', '')

	engine = ScriptedContainerEngine(answers)
	monkeypatch.setattr(handlers, 'detect_engine', lambda: engine)
	return engine


def test_purge_keeps_running_containers(monkeypatch):
	"""Without force, running containers stay, and an image they hold stays too."""

	reference = 'localhost/saltstack-formula-tester/rocky_linux-9:salt-3008-amd64'
	engine = purge_engine(monkeypatch, image_rm_fails=(reference,))
	with image_lock(reference):
		pass
	result = purge_builds()
	assert result == {'containers_removed': ['stopped1'], 'containers_kept': ['running1'], 'images_removed': ['sha256:b'], 'images_kept': [reference]}
	assert ['rm', '--force', '--volumes', 'running1'] not in engine.commands
	assert lock_path(reference).exists()


def test_purge_force(monkeypatch):
	"""With force, everything labelled goes, lock files included."""

	reference = 'localhost/saltstack-formula-tester/rocky_linux-9:salt-3008-amd64'
	engine = purge_engine(monkeypatch)
	with image_lock(reference):
		pass
	result = purge_builds(force=True)
	assert result == {'containers_removed': ['running1', 'stopped1'], 'containers_kept': [], 'images_removed': [reference, 'sha256:b'], 'images_kept': []}
	assert ['image', 'rm', reference] in engine.commands
	assert not lock_path(reference).exists()


def test_purge_one_platform(monkeypatch):
	"""Purging one platform filters on its osfinger label."""

	engine = purge_engine(monkeypatch)
	purge_builds(osfinger='Rocky Linux-9')
	filters = [command[command.index('--filter') + 1] for command in engine.commands if '--filter' in command]
	assert filters == [f'label={OSFINGER_LABEL}=Rocky Linux-9'] * 2
