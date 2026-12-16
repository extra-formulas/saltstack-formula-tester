#!python
"""Tests for container engine detection.

Detection runs real subprocesses against small fake engine commands written to a temporary directory, which becomes the only entry in ``PATH``.
"""

from shutil import which

from pytest import fixture, mark, raises

from saltstack_formula_tester.catalog.engine import ContainerEngine, EngineError, detect_engine
from saltstack_formula_tester.catalog.handlers import ContainerHandler

WORKING_INFO = 'echo \'{"ok": true}\''
BROKEN_INFO = 'echo "Cannot connect to the daemon" >&2; exit 1'


@fixture
def fake_bin(tmp_path, monkeypatch):
	"""A directory of fake engine commands, set as the only ``PATH`` entry.

	The returned function writes a fake command: its ``--version`` output and the shell code it runs for ``info``.

	:returns: the fake command writer
	:rtype: callable
	"""

	bin_dir = tmp_path / 'bin'
	bin_dir.mkdir()
	monkeypatch.setenv('PATH', str(bin_dir))
	detect_engine.cache_clear()

	def writer(name, version_line, info_code=WORKING_INFO):
		"""Write a fake engine command."""

		script = bin_dir / name
		script.write_text(f'#!/bin/sh\ncase "$1" in\n--version) echo "{version_line}" ;;\ninfo) {info_code} ;;\n*) echo "unexpected: $*" >&2; exit 2 ;;\nesac\n')
		script.chmod(0o755)
		return str(script)

	return writer


def test_podman_preferred(fake_bin):
	"""With both engines usable, Podman wins."""

	podman = fake_bin('podman', 'podman version 5.4.0')
	fake_bin('docker', 'Docker version 29.1.3, build abc')
	assert detect_engine() == ContainerEngine('podman', podman)


def test_docker_fallback(fake_bin):
	"""Without Podman, Docker is used."""

	docker = fake_bin('docker', 'Docker version 29.1.3, build abc')
	assert detect_engine() == ContainerEngine('docker', docker)


def test_unusable_podman_skipped(fake_bin):
	"""An installed but unusable engine is skipped."""

	fake_bin('podman', 'podman version 5.4.0', info_code=BROKEN_INFO)
	docker = fake_bin('docker', 'Docker version 29.1.3, build abc')
	assert detect_engine() == ContainerEngine('docker', docker)


def test_docker_command_that_is_podman(fake_bin):
	"""A ``docker`` command that reports Podman is identified as Podman."""

	shim = fake_bin('docker', 'podman version 5.4.0')
	assert detect_engine() == ContainerEngine('podman', shim)


def test_nothing_usable(fake_bin):
	"""With no usable engine, the error says why each candidate was rejected."""

	fake_bin('docker', 'Docker version 29.1.3, build abc', info_code=BROKEN_INFO)
	with raises(EngineError) as error:
		detect_engine()
	assert 'podman: not found' in str(error.value)
	assert 'Cannot connect to the daemon' in str(error.value)


def test_unknown_command_rejected(fake_bin):
	"""A command that doesn't identify as a known engine is rejected."""

	fake_bin('podman', 'something else 1.0')
	with raises(EngineError, match='did not identify a known engine'):
		detect_engine()


def test_result_is_cached(fake_bin):
	"""Detection runs once; later calls return the same engine even if the host changes."""

	docker = fake_bin('docker', 'Docker version 29.1.3, build abc')
	assert detect_engine() == ContainerEngine('docker', docker)
	fake_bin('podman', 'podman version 5.4.0')
	assert detect_engine() == ContainerEngine('docker', docker)


def test_failure_is_not_cached(fake_bin):
	"""A failed detection is retried on the next call."""

	with raises(EngineError):
		detect_engine()
	docker = fake_bin('docker', 'Docker version 29.1.3, build abc')
	assert detect_engine() == ContainerEngine('docker', docker)


def test_call_json_and_errors(fake_bin):
	"""Commands return parsed JSON, and failures raise EngineError."""

	engine = ContainerEngine('docker', fake_bin('docker', 'Docker version 29.1.3, build abc'))
	assert engine.info() == {'ok': True}
	with raises(EngineError, match='unexpected: ps'):
		engine.call(['ps'])


def test_unknown_engine_name():
	"""Only known engine names are accepted."""

	with raises(ValueError, match="unknown engine 'lxc'"):
		ContainerEngine('lxc', '/usr/bin/lxc')


def test_handler_explicit_engine(tmp_path):
	"""An explicit engine is used as given, without detection."""

	engine = ContainerEngine('podman', '/usr/bin/podman')
	handler = ContainerHandler('Debian-12', tmp_path / 'Containerfile', '3008', 'amd64', engine=engine)
	assert handler.engine is engine


def test_handler_detects_engine(tmp_path, monkeypatch):
	"""Without an explicit engine, the handler uses the detected one."""

	engine = ContainerEngine('docker', '/usr/bin/docker')
	monkeypatch.setattr('saltstack_formula_tester.catalog.handlers.detect_engine', lambda: engine)
	handler = ContainerHandler('Debian-12', tmp_path / 'Containerfile', '3008', 'amd64')
	assert handler.engine is engine


@mark.skipif(which('podman') is None and which('docker') is None, reason='no container engine installed')
def test_detect_on_this_host():
	"""On a host with an engine, detection finds a usable one."""

	detect_engine.cache_clear()
	engine = detect_engine()
	assert engine.name in ('podman', 'docker')
	assert isinstance(engine.info(), dict)
