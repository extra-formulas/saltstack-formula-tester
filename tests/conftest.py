#!python
"""Shared test fixtures."""

from pytest import fixture
from yaml import safe_dump

pytest_plugins = ['pytester']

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
