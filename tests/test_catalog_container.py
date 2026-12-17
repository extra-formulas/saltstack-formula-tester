#!python
"""Tests for the container handler's image handling."""

from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory

from pytest import fixture, mark, raises

from saltstack_formula_tester.catalog import osfinger
from saltstack_formula_tester.catalog.engine import SYSTEMD_RUN_OPTIONS, EngineError
from saltstack_formula_tester.catalog.handlers import BASELINE_SIZE_LABEL, DEFINITION_LABEL, MAX_LAYERS, SALT_CALL, SESSION_IMAGES, SESSION_LABEL, UPGRADE_SCRIPT, Container, ContainerHandler, definition_digest, image_name, session_id

REFERENCE = 'localhost/saltstack-formula-tester/rocky_linux-9:salt-3008-amd64'


class FakeEngine:
	"""Records what the handler asks of an engine, without running anything.

	:param images: existing images: reference mapped to ``(image ID, size, layer count, labels)``
	:type images: dict
	:param run_fails: whether running a container fails
	:type run_fails: bool
	"""

	name = 'fake'
	command = '/usr/bin/fake'

	def __init__(self, images, run_fails=False, build_fails=False):
		"""Magic initialization method."""

		self.details = {}
		self.references = {}
		for reference, (image_id, size, layers, labels) in images.items():
			self.references[reference] = image_id
			self.details[image_id] = {'Size': size, 'RootFS': {'Layers': ['layer'] * layers}, 'Config': {'Labels': dict(labels)}}
		self.run_fails = run_fails
		self.build_fails = build_fails
		self.histories = {}
		self.builds = []
		self.calls = []
		self.removed = []

	def build(self, context, containerfile, reference, build_args, labels, platform, pull=True, use_cache=True):
		"""Pretend to build: record the request and register the image."""

		if self.build_fails:
			raise EngineError('fake: build failed')
		self.builds.append({'context': context, 'containerfile': containerfile, 'containerfile_text': containerfile.read_text(), 'reference': reference, 'build_args': build_args, 'labels': labels, 'platform': platform, 'pull': pull, 'use_cache': use_cache})
		image_id = f'sha256:built-{len(self.builds)}'
		self.references[reference] = image_id
		self.details[image_id] = {'Size': 100, 'RootFS': {'Layers': ['layer']}, 'Config': {'Labels': dict(labels)}}
		return image_id

	def call(self, arguments, input_text=None):
		"""Pretend to run a command."""

		self.calls.append(list(arguments))
		if self.run_fails:
			raise EngineError('fake: command failed')
		return ''

	def image_details(self, image):
		"""Describe a pretend image."""

		if image not in self.details:
			raise EngineError(f'fake: no such image: {image}')
		return self.details[image]

	def image_history(self, image):
		"""The pretend build history of an image: itself, then its intermediates."""

		return [image] + self.histories.get(image, [])

	def image_id(self, reference):
		"""Look up a pretend image."""

		return self.references.get(reference)

	def remove_image(self, image):
		"""Pretend to remove an image."""

		self.removed.append(image)
		return True


@fixture(autouse=True)
def isolated_session(tmp_path, monkeypatch):
	"""Give every test its own session ID, session image cache and lock directory."""

	monkeypatch.setenv('SALTSTACK_FORMULA_TESTER_SESSION', 'current-session')
	monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
	session_id.cache_clear()
	SESSION_IMAGES.clear()
	yield
	session_id.cache_clear()
	SESSION_IMAGES.clear()


def write_definition(platform_dir):
	"""Write the small definition every test platform uses."""

	platform_dir.mkdir()
	(platform_dir / 'Containerfile').write_text('FROM scratch\n')
	(platform_dir / 'upgrade').write_text('#!/bin/sh\n')


def current_digest():
	"""The digest of the definition :func:`write_definition` writes."""

	with TemporaryDirectory() as directory:
		write_definition(Path(directory) / 'platform')
		return definition_digest(Path(directory) / 'platform')


def make_handler(tmp_path, engine, osfinger_name='Rocky Linux-9', salt_version='3008'):
	"""A container handler over a small definition directory."""

	write_definition(tmp_path / osfinger_name)
	return ContainerHandler(osfinger_name, tmp_path / osfinger_name / 'Containerfile', salt_version, 'amd64', engine=engine)


def existing(size=100, layers=3, labels=None):
	"""An existing image for the handler's reference, built from the current definition by an earlier session.

	The given labels are added to (or replace) those defaults.
	"""

	image_labels = {DEFINITION_LABEL: current_digest(), SESSION_LABEL: 'earlier-session'}
	if labels is not None:
		image_labels.update(labels)
	return {REFERENCE: ('sha256:current', size, layers, image_labels)}


@mark.parametrize('osfinger_name, expected', [
	('Debian-12', 'debian-12'),
	('Rocky Linux-9', 'rocky_linux-9'),
	('Pop!_OS-22.04', 'pop-os-22.04'),
	('A  B', 'a__b'),
	('A   B', 'a-b'),
	(' Windows-2022Server ', 'windows-2022server'),
])
def test_image_name(osfinger_name, expected):
	"""Osfingers become valid OCI name components."""

	assert image_name(osfinger_name) == expected


def test_image_name_nothing_usable():
	"""A name with nothing usable is rejected."""

	with raises(ValueError, match='nothing usable'):
		image_name('!!!')


def test_image_reference(tmp_path):
	"""The reference combines namespace, name, Salt version and architecture."""

	handler = make_handler(tmp_path, FakeEngine({}), salt_version='3008.6')
	assert handler.image_reference == 'localhost/saltstack-formula-tester/rocky_linux-9:salt-3008.6-amd64'


def test_builds_when_missing(tmp_path):
	"""A missing image is built from the platform's Containerfile and directory."""

	engine = FakeEngine({})
	handler = make_handler(tmp_path, engine)
	assert handler.image() == 'sha256:built-1'
	build = engine.builds[0]
	assert build['context'] == tmp_path / 'Rocky Linux-9'
	assert build['containerfile'] == tmp_path / 'Rocky Linux-9' / 'Containerfile'
	assert build['reference'] == REFERENCE
	assert build['build_args'] == {'SALT_VERSION': '3008', 'TARGETARCH': 'amd64'}
	assert build['platform'] == 'linux/amd64'
	assert (build['pull'], build['use_cache']) == (True, True)
	assert build['labels']['saltstack-formula-tester.osfinger'] == 'Rocky Linux-9'
	assert build['labels'][DEFINITION_LABEL] == definition_digest(tmp_path / 'Rocky Linux-9')
	assert build['labels'][SESSION_LABEL] == 'current-session'
	assert 'saltstack-formula-tester.built-at' in build['labels']
	assert engine.calls == [['run', '--rm', 'sha256:built-1', 'test', '-x', UPGRADE_SCRIPT]]
	assert engine.removed == []


def test_updates_existing(tmp_path):
	"""An existing image within limits is updated in place, and the old one removed."""

	engine = FakeEngine(existing(size=100))
	assert make_handler(tmp_path, engine).image() == 'sha256:built-1'
	build = engine.builds[0]
	assert build['containerfile_text'] == f'FROM {REFERENCE}\nRUN {UPGRADE_SCRIPT}\n'
	assert build['reference'] == REFERENCE
	assert (build['pull'], build['use_cache']) == (False, False)
	assert build['labels'][BASELINE_SIZE_LABEL] == '100'
	assert build['labels'][SESSION_LABEL] == 'current-session'
	assert 'saltstack-formula-tester.updated-at' in build['labels']
	assert engine.removed == ['sha256:current']


def test_update_keeps_baseline(tmp_path):
	"""Later updates don't overwrite the original size."""

	engine = FakeEngine(existing(size=120, labels={SESSION_LABEL: 'earlier-session', BASELINE_SIZE_LABEL: '100'}))
	make_handler(tmp_path, engine).image()
	assert BASELINE_SIZE_LABEL not in engine.builds[0]['labels']


def test_rebuilds_when_too_many_layers(tmp_path):
	"""Past the layer limit, the image is rebuilt from scratch."""

	engine = FakeEngine(existing(layers=MAX_LAYERS + 1))
	make_handler(tmp_path, engine).image()
	assert engine.builds[0]['pull'] is True
	assert engine.builds[0]['containerfile'] == tmp_path / 'Rocky Linux-9' / 'Containerfile'
	assert engine.removed == ['sha256:current']


def test_rebuilds_when_definition_changed(tmp_path):
	"""An image built from an older platform directory is rebuilt, not updated."""

	engine = FakeEngine(existing(labels={DEFINITION_LABEL: 'older-digest'}))
	make_handler(tmp_path, engine).image()
	assert engine.builds[0]['pull'] is True
	assert engine.builds[0]['containerfile'] == tmp_path / 'Rocky Linux-9' / 'Containerfile'


def test_rebuilds_when_definition_unknown(tmp_path):
	"""An image that doesn't say what it was built from is rebuilt."""

	engine = FakeEngine({REFERENCE: ('sha256:current', 100, 3, {SESSION_LABEL: 'earlier-session'})})
	make_handler(tmp_path, engine).image()
	assert engine.builds[0]['pull'] is True


def test_rebuilds_when_grown_too_much(tmp_path):
	"""Past the size limit, compared with the original, the image is rebuilt."""

	engine = FakeEngine(existing(size=151, labels={SESSION_LABEL: 'earlier-session', BASELINE_SIZE_LABEL: '100'}))
	make_handler(tmp_path, engine).image()
	assert engine.builds[0]['pull'] is True


def test_updates_at_size_limit(tmp_path):
	"""Exactly at the size limit, the image is still updated."""

	engine = FakeEngine(existing(size=150, labels={SESSION_LABEL: 'earlier-session', BASELINE_SIZE_LABEL: '100'}))
	make_handler(tmp_path, engine).image()
	assert engine.builds[0]['pull'] is False


def test_reuses_image_prepared_by_this_session(tmp_path):
	"""An image another process of this session prepared is used as is."""

	engine = FakeEngine(existing(labels={SESSION_LABEL: 'current-session'}))
	assert make_handler(tmp_path, engine).image() == 'sha256:current'
	assert engine.builds == []
	assert engine.removed == []


def test_prepared_once_per_process(tmp_path):
	"""Within a process, the image is prepared once; later calls don't touch the engine."""

	engine = FakeEngine(existing())
	handler = make_handler(tmp_path, engine)
	first = handler.image()
	engine.references.clear()
	assert handler.image() == first
	assert len(engine.builds) == 1


def test_build_requires_upgrade_script(tmp_path):
	"""An image without the upgrade script is rejected."""

	engine = FakeEngine({}, run_fails=True)
	with raises(EngineError, match='has no executable'):
		make_handler(tmp_path, engine).build()


def test_definition_digest_tracks_every_file(tmp_path):
	"""Changing any file in the definition directory changes the digest."""

	(tmp_path / 'Containerfile').write_text('FROM scratch\n')
	(tmp_path / 'upgrade').write_text('#!/bin/sh\n')
	before = definition_digest(tmp_path)
	(tmp_path / 'upgrade').write_text('#!/bin/sh\necho changed\n')
	assert definition_digest(tmp_path) != before


def test_removes_intermediates(tmp_path):
	"""After a build, untagged intermediates are removed and tagged ones kept."""

	engine = FakeEngine(existing())
	engine.histories['sha256:built-1'] = ['sha256:step-2', 'sha256:step-1', 'sha256:tagged']
	engine.details['sha256:step-2'] = {'RepoTags': []}
	engine.details['sha256:step-1'] = {}
	engine.details['sha256:tagged'] = {'RepoTags': ['example:latest']}
	make_handler(tmp_path, engine).image()
	assert engine.removed == ['sha256:current', 'sha256:step-2', 'sha256:step-1']


def test_intermediates_already_gone(tmp_path):
	"""Intermediates that vanished (removed along with a child) are skipped."""

	engine = FakeEngine(existing())
	engine.histories['sha256:built-1'] = ['sha256:gone', 'sha256:step-1']
	engine.details['sha256:step-1'] = {}
	assert make_handler(tmp_path, engine).image() == 'sha256:built-1'
	assert engine.removed == ['sha256:current', 'sha256:step-1']


def test_reuse_removes_nothing(tmp_path):
	"""Reusing an image prepared by this session doesn't clean anything up."""

	engine = FakeEngine(existing(labels={SESSION_LABEL: 'current-session'}))
	engine.histories['sha256:current'] = ['sha256:step-1']
	engine.details['sha256:step-1'] = {}
	make_handler(tmp_path, engine).image()
	assert engine.removed == []


def test_update_failure_uses_existing(tmp_path, caplog):
	"""If updating fails, the existing image is used, with a warning."""

	engine = FakeEngine(existing(), build_fails=True)
	assert make_handler(tmp_path, engine).image() == 'sha256:current'
	assert engine.removed == []
	assert 'using the existing image as is' in caplog.text


def test_rebuild_failure_uses_existing(tmp_path):
	"""If a rebuild fails, the existing image is used too."""

	engine = FakeEngine(existing(layers=MAX_LAYERS + 1), build_fails=True)
	assert make_handler(tmp_path, engine).image() == 'sha256:current'


def test_missing_image_build_failure_raises(tmp_path):
	"""Without an image to fall back on, a failed build is an error."""

	engine = FakeEngine({}, build_fails=True)
	with raises(EngineError, match='build failed'):
		make_handler(tmp_path, engine).image()


class ScriptedEngine:
	"""An engine whose commands answer from a script, recording every command line.

	:param name: the engine name to report
	:type name: str
	:param answers: callable taking the argument list, returning ``(returncode, stdout, stderr)``
	:type answers: callable
	"""

	command = '/usr/bin/fake'

	def __init__(self, name, answers):
		"""Magic initialization method."""

		self.name = name
		self.answers = answers
		self.commands = []

	def call(self, arguments, input_text=None):
		"""Run a pretend command, failing on a nonzero status."""

		result = self.execute(arguments, input_text=input_text)
		if result.returncode:
			raise EngineError(f'fake: {result.stderr}')
		return result.stdout

	def execute(self, arguments, input_text=None):
		"""Run a pretend command."""

		self.commands.append((list(arguments), input_text))
		returncode, stdout, stderr = self.answers(list(arguments))
		return CompletedProcess(arguments, returncode, stdout, stderr)


def booting_answers(states, running='true'):
	"""Answers for a container that reports the given systemd states, in turn."""

	remaining = list(states)

	def answers(arguments):
		"""Answer one command."""

		if arguments[-2:] == ['systemctl', 'is-system-running']:
			state = remaining.pop(0) if len(remaining) > 1 else remaining[0]
			return (0 if state == 'running' else 1, f'{state}\n', '')
		if arguments[:2] == ['container', 'inspect']:
			return (0, f'{running}\n', '')
		return (0, '', '')

	return answers


@mark.parametrize('engine_name', ['docker', 'podman'])
def test_start(tmp_path, monkeypatch, engine_name):
	"""Start runs the session image with the engine's systemd options and waits for boot."""

	monkeypatch.setattr('saltstack_formula_tester.catalog.handlers.sleep', lambda seconds: None)
	engine = ScriptedEngine(engine_name, booting_answers(['starting', 'degraded']))
	handler = make_handler(tmp_path, engine)
	monkeypatch.setattr(handler, 'image', lambda: 'sha256:session-image')
	container = handler.start()
	run_command = engine.commands[0][0]
	assert run_command[:2] == ['run', '--detach']
	assert run_command[-1] == 'sha256:session-image'
	assert f'{SESSION_LABEL}=current-session' in run_command
	assert run_command[-1 - len(SYSTEMD_RUN_OPTIONS[engine_name]):-1] == SYSTEMD_RUN_OPTIONS[engine_name]
	assert run_command[run_command.index('--name') + 1] == container.name
	assert container.name.startswith('saltstack-formula-tester-rocky_linux-9-')
	assert run_command[run_command.index('--hostname') + 1] == 'rocky-linux-9'


def test_start_removes_container_that_stopped(tmp_path, monkeypatch):
	"""A container that dies while booting is reported and removed."""

	monkeypatch.setattr('saltstack_formula_tester.catalog.handlers.sleep', lambda seconds: None)
	engine = ScriptedEngine('docker', booting_answers(['offline'], running='false'))
	handler = make_handler(tmp_path, engine)
	monkeypatch.setattr(handler, 'image', lambda: 'sha256:session-image')
	with raises(EngineError, match='stopped while booting'):
		handler.start()
	assert engine.commands[-1][0][:3] == ['rm', '--force', '--volumes']


def test_start_times_out(tmp_path, monkeypatch):
	"""Systemd not up in time is an error, and the container is removed."""

	monkeypatch.setattr('saltstack_formula_tester.catalog.handlers.sleep', lambda seconds: None)
	engine = ScriptedEngine('docker', booting_answers(['starting']))
	handler = make_handler(tmp_path, engine)
	monkeypatch.setattr(handler, 'image', lambda: 'sha256:session-image')
	with raises(EngineError, match='not up after 0 seconds'):
		handler.start(wait_timeout=0)
	assert engine.commands[-1][0][:3] == ['rm', '--force', '--volumes']


def test_container_context_manager_removes():
	"""Leaving the block removes the container, even on errors."""

	engine = ScriptedEngine('docker', lambda arguments: (0, '', ''))
	with raises(KeyError):
		with Container(engine, 'box') as container:
			raise KeyError('boom')
	assert engine.commands == [(['rm', '--force', '--volumes', 'box'], None)]


def test_container_run():
	"""Commands run through exec; input switches on interactive mode; failures are returned."""

	engine = ScriptedEngine('docker', lambda arguments: (3, 'out', 'err'))
	container = Container(engine, 'box')
	result = container.run(['false'])
	assert (result.returncode, result.stdout, result.stderr) == (3, 'out', 'err')
	container.run(['cat'], input_text='data')
	assert engine.commands == [(['exec', 'box', 'false'], None), (['exec', '--interactive', 'box', 'cat'], 'data')]


def test_container_put_files(tmp_path):
	"""Directories have their contents copied; files are copied as the destination."""

	(tmp_path / 'tree').mkdir()
	(tmp_path / 'file.txt').write_text('x')
	engine = ScriptedEngine('docker', lambda arguments: (0, '', ''))
	container = Container(engine, 'box')
	container.put_files(tmp_path / 'tree', '/srv/salt')
	container.put_files(tmp_path / 'file.txt', '/etc/app/app.conf')
	assert [command for command, input_text in engine.commands] == [
		['exec', 'box', 'mkdir', '-p', '/srv/salt'],
		['cp', f'{tmp_path / "tree"}/.', 'box:/srv/salt'],
		['exec', 'box', 'mkdir', '-p', '/etc/app'],
		['cp', str(tmp_path / 'file.txt'), 'box:/etc/app/app.conf'],
	]
	with raises(FileNotFoundError):
		container.put_files(tmp_path / 'missing', '/srv/salt')


def test_container_salt_call():
	"""Salt runs masterless; the JSON result is unwrapped from its ``local`` key."""

	engine = ScriptedEngine('docker', lambda arguments: (2, '{"local": {"state_|-x_|-x_|-run": {"result": false}}}', 'warning'))
	result = Container(engine, 'box').salt_call(['state.apply', 'x'])
	assert engine.commands[0][0] == ['exec', 'box'] + SALT_CALL + ['state.apply', 'x']
	assert result['retcode'] == 2
	assert result['return'] == {'state_|-x_|-x_|-run': {'result': False}}
	assert result['stderr'] == 'warning'


def test_container_salt_call_not_json():
	"""Output that isn't JSON leaves ``return`` empty and keeps the raw text."""

	engine = ScriptedEngine('docker', lambda arguments: (1, 'Traceback...', ''))
	result = Container(engine, 'box').salt_call(['state.apply', 'x'])
	assert result['return'] is None
	assert result['stdout'] == 'Traceback...'


@mark.integration
def test_real_prepare():
	"""Prepare the packaged Debian-12 image (build or update) and check Salt in it."""

	handler = osfinger('Debian-12')
	image_id = handler.image()
	details = handler.engine.image_details(image_id)
	assert details['Config']['Labels'][SESSION_LABEL] == session_id()
	output = handler.engine.call(['run', '--rm', image_id, 'salt-call', '--version'])
	assert output.startswith(f'salt-call {handler.salt_version}.')
	assert handler.image() == image_id


@mark.integration
def test_real_container(tmp_path):
	"""Start a real Debian-12 container, apply a state from copied files, and clean up."""

	(tmp_path / 'states' / 'demo').mkdir(parents=True)
	(tmp_path / 'states' / 'demo' / 'init.sls').write_text("demo_file:\n  file.managed:\n    - name: /etc/demo.conf\n    - contents: {{ pillar.get('demo_value', 'unset') }}\n")
	handler = osfinger('Debian-12')
	with handler.start() as container:
		assert container.run(['systemctl', 'is-system-running']).stdout.strip() in ('running', 'degraded')
		container.put_files(tmp_path / 'states', '/srv/salt')
		result = container.salt_call(['state.apply', 'demo', 'pillar={"demo_value": "hello"}'])
		assert result['retcode'] == 0, result
		assert container.run(['cat', '/etc/demo.conf']).stdout.strip() == 'hello'
	assert handler.engine.call(['ps', '--all', '--quiet', '--filter', f'name={container.name}']).strip() == ''


DUMMY_FORMULA = Path(__file__).parent / 'data' / 'dummy-formula'


def test_install_formula():
	"""The module and the custom module directories are copied to the file root, then synced; nothing else is copied."""

	engine = ScriptedEngine('docker', lambda arguments: (0, '{"local": {}}', ''))
	modules = Container(engine, 'box').install_formula(DUMMY_FORMULA)
	assert modules == ['dummy']
	copies = [arguments for arguments, _ in engine.commands if arguments[0] == 'cp']
	assert copies == [['cp', f'{DUMMY_FORMULA}/_modules/.', 'box:/srv/salt/_modules'], ['cp', f'{DUMMY_FORMULA}/_states/.', 'box:/srv/salt/_states'], ['cp', f'{DUMMY_FORMULA}/dummy/.', 'box:/srv/salt/dummy']]
	assert engine.commands[-1][0] == ['exec', 'box'] + SALT_CALL + ['saltutil.sync_all']


def test_install_formula_needs_a_module(tmp_path):
	"""A directory without any module directory is refused before anything is copied."""

	(tmp_path / '_modules').mkdir()
	(tmp_path / 'docs').mkdir()
	engine = ScriptedEngine('docker', lambda arguments: (0, '', ''))
	with raises(ValueError, match='no formula module'):
		Container(engine, 'box').install_formula(tmp_path)
	assert not [arguments for arguments, _ in engine.commands if arguments[0] == 'cp']


def test_install_formula_sync_failure():
	"""A failed sync of the custom modules is an error."""

	def answers(arguments):
		"""Everything works but the sync."""

		if arguments[-1] == 'saltutil.sync_all':
			return (1, '', 'module failed to load\n')
		return (0, '', '')

	with raises(EngineError, match='module failed to load'):
		Container(ScriptedEngine('docker', answers), 'box').install_formula(DUMMY_FORMULA)


def test_apply_formula_command_line():
	"""The formula's only module is applied, with the pillar inline as JSON, and test mode when asked."""

	engine = ScriptedEngine('docker', lambda arguments: (0, '{"local": {}}', ''))
	Container(engine, 'box').apply_formula(DUMMY_FORMULA, pillar={'dummy': {'use': True}}, test=True)
	assert engine.commands[-1][0] == ['exec', 'box'] + SALT_CALL + ['state.apply', 'dummy', 'pillar={"dummy": {"use": true}}', 'test=True']
