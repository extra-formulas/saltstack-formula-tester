#!python
"""Checks on the packaged platforms themselves, run in real containers.

Every platform with a container definition is started once per Salt major version it supports, and two things must hold:

- it boots clean: systemd reaches ``running``, with no failed unit. A unit that can't work in a container is taken out of the image (removed, or masked when it can't be removed), never tolerated;
- Salt's own ``osfinger`` grain equals the platform's catalog name. A mismatch means the definition installs something else than its name says, or that a Salt version reports the platform under another name (which calls for an alias in ``catalog.yaml``).
"""

from pytest import fixture, mark, param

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
			parameters.append(param((name, salt_version), id=f'{name}-salt{salt_version}'))
	return parameters


@fixture(scope='module', params=container_platforms())
def platform_container(request):
	"""A started container of a packaged platform, shared by the checks on it.

	:returns: the platform's catalog name and its running container
	:rtype: tuple
	"""

	platform_name, salt_version = request.param
	handler = osfinger(platform_name, salt_version=salt_version, kind='container')
	with handler.start() as container:
		yield platform_name, container


@mark.integration
def test_clean_boot(platform_container):
	"""systemd, inside the container, is running with no failed unit."""

	platform_name, container = platform_container
	state = container.run(['systemctl', 'is-system-running']).stdout.strip()
	failed = container.run(['systemctl', '--failed', '--no-legend', '--plain']).stdout.strip()
	assert (state, failed) == ('running', ''), f'{platform_name} booted {state}, failed units:\n{failed}'


@mark.integration
def test_osfinger_grain_matches(platform_container):
	"""Salt's osfinger grain, inside the container, equals the platform's catalog name."""

	platform_name, container = platform_container
	result = container.salt_call(['grains.get', 'osfinger'])
	assert result['retcode'] == 0, result
	assert result['return'] == platform_name
