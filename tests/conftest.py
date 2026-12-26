#!python
"""Shared test fixtures."""

from pytest import fixture
from yaml import safe_dump

pytest_plugins = ['pytester']

# How nested pytest sessions load the harness's plugin from this source tree. Installing the package registers it through its pytest11 entry point, but the tests must also pass where the package isn't installed (as in CI). Loading the module explicitly while the entry point is installed too fails ("already registered under a different name"), so the entry point is blocked first, and the same plugin loads either way.
PLUGIN_OPTIONS = ['-p', 'no:saltstack_formula_tester', '-p', 'saltstack_formula_tester.pytest_plugin']

BASE_CATALOG = {
	'salt_default': '3008',
	'defaults': {
		'salt': ['3006', '3007', '3008'],
		'arch': ['amd64', 'arm64'],
	},
	'platforms': {
		'Windows-2022Server': {'salt': ['3008'], 'arch': ['amd64']},
	},
	'aliases': {
		'osfinger': {'Rocky-9': 'Rocky Linux-9'},
	},
}


@fixture
def plugin_options():
	"""The command line options that load the harness's plugin in a nested pytest run (see :data:`PLUGIN_OPTIONS`).

	:returns: the options
	:rtype: list
	"""

	return list(PLUGIN_OPTIONS)


@fixture
def pytester(pytester, monkeypatch):
	"""pytest's pytester, with the harness's plugin loaded in the sessions it runs (see :data:`PLUGIN_OPTIONS`).

	Pytester clears ``PYTEST_ADDOPTS`` when it starts, so the options are set after that.

	:returns: the pytester
	:rtype: pytest.Pytester
	"""

	monkeypatch.setenv('PYTEST_ADDOPTS', ' '.join(PLUGIN_OPTIONS))
	return pytester


@fixture
def make_catalog(tmp_path):
	"""Build a catalog in a temporary directory.

	The returned function takes the catalog data (defaults to a copy of :data:`BASE_CATALOG`) and a mapping of platform directory name to the definitions it holds, and returns the catalog root.

	:returns: the catalog builder
	:rtype: callable
	"""

	def builder(data=None, platforms=None):
		"""Write the catalog and return its root."""

		if data is None:
			data = BASE_CATALOG
		if platforms is None:
			platforms = {
				'Debian-12': ['container'],
				'Rocky Linux-9': ['container', 'vm'],
				'Windows-2022Server': ['vm'],
			}
		(tmp_path / 'catalog.yaml').write_text(safe_dump(data))
		for osfinger, kinds in platforms.items():
			platform_dir = tmp_path / 'platforms' / osfinger
			platform_dir.mkdir(parents=True)
			if 'container' in kinds:
				(platform_dir / 'Containerfile').write_text('FROM scratch\n')
			if 'vm' in kinds:
				(platform_dir / 'vm').mkdir()
		return tmp_path

	return builder
