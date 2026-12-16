#!python
"""Checks on the packaged platforms themselves, run in real containers.

Every platform with a container definition is started once per Salt major version it supports, and Salt's own ``osfinger`` grain must equal the platform's catalog name. A mismatch means the definition installs something else than its name says, or that a Salt version reports the platform under another name (which calls for an alias in ``catalog.yaml``).
"""

from pytest import mark, param

from saltstack_formula_tester.catalog import default_resolver, osfinger


def container_platforms():
	"""Every packaged platform with a container definition, with each Salt major version it supports.

	:returns: pytest parameters, with ids like ``Debian-12-salt3008``
	:rtype: list
	"""

	resolver = default_resolver()
	parameters = []
	for name, definitions in resolver.platforms.items():
		if 'container' not in definitions:
			continue
		for salt_version in resolver.lookup(name)['salt']:
			parameters.append(param(name, salt_version, id=f'{name}-salt{salt_version}'))
	return parameters


@mark.integration
@mark.parametrize('platform_name, salt_version', container_platforms())
def test_osfinger_grain_matches(platform_name, salt_version):
	"""Salt's osfinger grain, inside the container, equals the platform's catalog name."""

	handler = osfinger(platform_name, salt_version=salt_version, kind='container')
	with handler.start() as container:
		result = container.salt_call(['grains.get', 'osfinger'])
	assert result['retcode'] == 0, result
	assert result['return'] == platform_name
