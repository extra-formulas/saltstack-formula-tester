#!python
"""Tests for the catalog factory."""

from pytest import fixture, raises

from saltstack_formula_tester.catalog import osfinger
from saltstack_formula_tester.catalog.handlers import ContainerHandler, VMHandler
from saltstack_formula_tester.catalog.resolver import Resolver


@fixture
def resolver(make_catalog):
	"""A resolver over the test catalog."""

	return Resolver(make_catalog())


@fixture(autouse=True)
def amd64_host(monkeypatch):
	"""Pretend every test runs on an x86_64 machine."""

	monkeypatch.setattr('saltstack_formula_tester.catalog.machine', lambda: 'x86_64')


def test_defaults(resolver):
	"""No options: default Salt version, host architecture, container."""

	handler = osfinger('Debian-12', resolver=resolver)
	assert isinstance(handler, ContainerHandler)
	assert handler.osfinger == 'Debian-12'
	assert handler.definition.name == 'Containerfile'
	assert handler.salt_version == '3008'
	assert handler.arch == 'amd64'


def test_container_preferred(resolver):
	"""With both definitions, the container wins."""

	assert isinstance(osfinger('Rocky Linux-9', resolver=resolver), ContainerHandler)


def test_vm_when_only_vm(resolver):
	"""Without a container definition, the VM is used."""

	handler = osfinger('Windows-2022Server', resolver=resolver)
	assert isinstance(handler, VMHandler)
	assert handler.definition.name == 'vm'


def test_forced_kind(resolver):
	"""An explicit kind is honoured when the platform has it."""

	assert isinstance(osfinger('Rocky Linux-9', kind='vm', resolver=resolver), VMHandler)


def test_alias(resolver):
	"""Aliases reach the canonical platform."""

	assert osfinger('Rocky-9', resolver=resolver).osfinger == 'Rocky Linux-9'


def test_explicit_options(resolver):
	"""Explicit Salt version and architecture are used as given."""

	handler = osfinger('Debian-12', salt_version='3006', arch='arm64', resolver=resolver)
	assert handler.salt_version == '3006'
	assert handler.arch == 'arm64'


def test_exact_release_passes_through(resolver):
	"""An exact release is passed to the handler as given, checked only by its major version."""

	assert osfinger('Debian-12', salt_version='3007.18', resolver=resolver).salt_version == '3007.18'


def test_numeric_salt_version(resolver):
	"""A Salt version given as a number is treated as a string."""

	assert osfinger('Debian-12', salt_version=3008, resolver=resolver).salt_version == '3008'


def test_invalid_salt_version(resolver):
	"""Salt versions must look like a major version or a release."""

	with raises(ValueError, match="invalid Salt version 'latest'"):
		osfinger('Debian-12', salt_version='latest', resolver=resolver)


def test_host_arch_mapping(resolver, monkeypatch):
	"""Machine names are translated to OCI architecture names."""

	monkeypatch.setattr('saltstack_formula_tester.catalog.machine', lambda: 'aarch64')
	assert osfinger('Debian-12', resolver=resolver).arch == 'arm64'


def test_unavailable_kind(resolver):
	"""Forcing a kind the platform doesn't have fails."""

	with raises(ValueError, match='has no container definition'):
		osfinger('Windows-2022Server', kind='container', resolver=resolver)


def test_unknown_kind(resolver):
	"""Only known kinds are accepted."""

	with raises(ValueError, match="unknown kind 'jail'"):
		osfinger('Debian-12', kind='jail', resolver=resolver)


def test_unsupported_salt(resolver):
	"""A Salt version the platform doesn't support fails."""

	with raises(ValueError, match='does not support Salt 3006'):
		osfinger('Windows-2022Server', salt_version='3006.31', resolver=resolver)


def test_unsupported_arch(resolver):
	"""An architecture the platform doesn't support fails."""

	with raises(ValueError, match='does not support architecture arm64'):
		osfinger('Windows-2022Server', arch='arm64', resolver=resolver)


def test_unknown_platform(resolver):
	"""Unknown platforms raise LookupError from the resolver."""

	with raises(LookupError):
		osfinger('Plan9-4', resolver=resolver)


def test_packaged_catalog():
	"""Without a resolver, the packaged catalog is used."""

	handler = osfinger('Debian-12')
	assert isinstance(handler, ContainerHandler)
	assert handler.salt_version == '3008'
