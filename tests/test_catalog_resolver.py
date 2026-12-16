#!python
"""Tests for the catalog resolver."""

from copy import deepcopy

from pytest import raises

from saltstack_formula_tester.catalog.resolver import Resolver

from conftest import BASE_CATALOG


def test_lookup_applies_defaults(make_catalog):
	"""A platform without overrides gets the default settings."""

	root = make_catalog()
	record = Resolver(root).lookup('Debian-12')
	assert record['osfinger'] == 'Debian-12'
	assert record['path'] == root / 'platforms' / 'Debian-12'
	assert record['definitions'] == {'container': root / 'platforms' / 'Debian-12' / 'Containerfile'}
	assert record['salt'] == ['3006', '3007', '3008']
	assert record['arch'] == ['amd64', 'arm64']


def test_lookup_applies_overrides(make_catalog):
	"""Per-platform settings replace the defaults."""

	record = Resolver(make_catalog()).lookup('Windows-2022Server')
	assert record['salt'] == ['3008']
	assert record['arch'] == ['amd64']
	assert list(record['definitions']) == ['vm']


def test_lookup_handles_spaces_and_both_kinds(make_catalog):
	"""Directory names with spaces work, and both definitions are reported."""

	record = Resolver(make_catalog()).lookup('Rocky Linux-9')
	assert record['osfinger'] == 'Rocky Linux-9'
	assert set(record['definitions']) == {'container', 'vm'}


def test_lookup_resolves_aliases(make_catalog):
	"""An alias returns the record of its canonical platform."""

	record = Resolver(make_catalog()).lookup('Rocky-9')
	assert record['osfinger'] == 'Rocky Linux-9'


def test_lookup_unknown_suggests(make_catalog):
	"""An unknown name raises LookupError with close matches."""

	with raises(LookupError, match='did you mean: Debian-12'):
		Resolver(make_catalog()).lookup('Debian-13')


def test_lookup_returns_copies(make_catalog):
	"""Changing a returned record doesn't change the resolver's data."""

	resolver = Resolver(make_catalog())
	resolver.lookup('Debian-12')['salt'].append('9999')
	assert resolver.lookup('Debian-12')['salt'] == ['3006', '3007', '3008']


def test_default_salt(make_catalog):
	"""The default Salt major version comes from the data."""

	assert Resolver(make_catalog()).default_salt == '3008'


def test_unquoted_versions_are_strings(make_catalog):
	"""Versions written as YAML numbers are read as strings."""

	data = deepcopy(BASE_CATALOG)
	data['salt_default'] = 3008
	data['defaults']['salt'] = [3007, 3008]
	data['platforms'] = {}
	resolver = Resolver(make_catalog(data))
	assert resolver.default_salt == '3008'
	assert resolver.lookup('Debian-12')['salt'] == ['3007', '3008']


def test_platform_without_definition_fails(make_catalog):
	"""A platform directory must hold at least one definition."""

	with raises(ValueError, match="'Debian-12' has no definition"):
		Resolver(make_catalog(platforms={'Debian-12': [], 'Rocky Linux-9': ['vm'], 'Windows-2022Server': ['vm']}))


def test_override_without_directory_fails(make_catalog):
	"""Overrides can't declare a platform that has no directory."""

	data = deepcopy(BASE_CATALOG)
	data['platforms']['Fedora-41'] = {'salt': ['3008']}
	with raises(ValueError, match="'Fedora-41', which is not a platform directory"):
		Resolver(make_catalog(data))


def test_alias_to_unknown_platform_fails(make_catalog):
	"""An alias must point to an existing platform."""

	data = deepcopy(BASE_CATALOG)
	data['aliases']['osfinger']['Rocky-8'] = 'Rocky Linux-8'
	with raises(ValueError, match="points to 'Rocky Linux-8'"):
		Resolver(make_catalog(data))


def test_alias_shadowing_platform_fails(make_catalog):
	"""An alias can't have the name of a platform directory."""

	data = deepcopy(BASE_CATALOG)
	data['aliases']['osfinger']['Debian-12'] = 'Rocky Linux-9'
	with raises(ValueError, match="alias 'Debian-12' is also a platform directory"):
		Resolver(make_catalog(data))


def test_default_salt_is_required(make_catalog):
	"""The default Salt major version must be present."""

	data = deepcopy(BASE_CATALOG)
	del data['salt_default']
	with raises(ValueError, match='"salt_default" is missing'):
		Resolver(make_catalog(data))


def test_default_salt_must_be_a_default(make_catalog):
	"""The default Salt version must be one of the default supported versions."""

	data = deepcopy(BASE_CATALOG)
	data['salt_default'] = '3009'
	with raises(ValueError, match='"salt_default"'):
		Resolver(make_catalog(data))


def test_settings_accept_only_major_versions(make_catalog):
	"""Settings list Salt major versions, not releases."""

	data = deepcopy(BASE_CATALOG)
	data['platforms']['Windows-2022Server']['salt'] = ['3008.6']
	with raises(ValueError, match="lists '3008.6', which is not a Salt major version"):
		Resolver(make_catalog(data))


def test_settings_reject_unknown_keys(make_catalog):
	"""Typos in settings are caught."""

	data = deepcopy(BASE_CATALOG)
	data['defaults']['archs'] = ['amd64']
	with raises(ValueError, match='unknown keys: archs'):
		Resolver(make_catalog(data))


def test_defaults_are_required(make_catalog):
	"""Every default setting must be present."""

	data = deepcopy(BASE_CATALOG)
	del data['defaults']['arch']
	with raises(ValueError, match='"defaults.arch" is missing'):
		Resolver(make_catalog(data))


def test_packaged_catalog_loads():
	"""The catalog shipped with the package is valid."""

	resolver = Resolver()
	assert resolver.default_salt == '3008'
	assert resolver.lookup('Debian-12')['definitions']['container'].name == 'Containerfile'
