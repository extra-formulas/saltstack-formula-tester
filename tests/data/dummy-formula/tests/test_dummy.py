#!python
"""The dummy formula's tests: what testing a formula with the harness looks like.

The harness's pytest plugin runs each test once per entry of ``test-matrix.yaml``, in a fresh container (the ``container`` fixture). The formula (the ``formula`` fixture) is applied with a test pillar whose values can be checked afterwards, then applied again to make sure it's idempotent, and the result is checked through Salt's own execution modules (portable across platforms) and plain commands.
"""

from saltstack_formula_tester.states import changed_states, failed_states

# What the formula's defaults say, repeated here on purpose: the test states the expected answers instead of reading them from the formula under test.
CRON = {
	'Debian': {'pkg': 'cron', 'service': 'cron'},
	'RedHat': {'pkg': 'cronie', 'service': 'crond'},
}
PLATFORM_NOTES = {'Rocky Linux-9': 'rocky-9 override'}
ENABLED = {'dummy': {'use': True, 'greeting': 'hi from the test pillar'}}
DISABLED = {'dummy': {'use': False}}


def grain(container, name):
	"""A grain of the container."""

	return container.salt_call(['grains.get', name])['return']


def salt(container, *arguments):
	"""The result of an execution module call in the container."""

	result = container.salt_call(list(arguments))
	assert result['retcode'] == 0, result
	return result['return']


def apply(container, formula, pillar=None):
	"""Apply the formula, which must not fail, and return the states it changed."""

	run = container.apply_formula(formula, pillar=pillar)
	assert failed_states(run) == {}
	return changed_states(run)


def test_disabled_without_pillar(container, formula):
	"""Without the use flag, the formula only says it's disabled."""

	run = container.apply_formula(formula)
	assert failed_states(run) == {}
	assert [result['__id__'] for result in run['return'].values()] == ['formula-dummy-is-disabled']
	assert not salt(container, 'file.directory_exists', '/etc/dummy')


def test_dry_run_changes_nothing(container, formula):
	"""With test=True, the formula reports what it would do and does none of it."""

	run = container.apply_formula(formula, pillar=ENABLED, test=True)
	assert failed_states(run) == {}
	assert set(changed_states(run)) >= {'dummy-config', 'dummy-banner'}
	assert not salt(container, 'file.directory_exists', '/etc/dummy')


def test_enabled(container, formula, salt_platform):
	"""With use set, cron is installed and running, and the files hold the merged values; a second run changes nothing."""

	cron = CRON[grain(container, 'os_family')]
	assert set(apply(container, formula, ENABLED)) >= {'dummy-config', 'dummy-banner'}
	assert apply(container, formula, ENABLED) == {}
	assert salt(container, 'pkg.version', cron['pkg'])
	assert salt(container, 'service.status', cron['service']) is True
	assert salt(container, 'service.enabled', cron['service']) is True
	config = salt(container, 'file.read', '/etc/dummy/dummy.conf')
	assert 'greeting = hi from the test pillar\n' in config
	assert f'platform_note = {PLATFORM_NOTES.get(salt_platform.osfinger, "generic")}\n' in config
	assert container.run(['cat', '/etc/dummy/banner']).stdout == '*** hi from the test pillar ***\n'


def test_disabled_removes_everything(container, formula):
	"""Setting use to false afterwards removes what the formula set up; a second run changes nothing."""

	cron = CRON[grain(container, 'os_family')]
	apply(container, formula, ENABLED)
	assert set(apply(container, formula, DISABLED)) >= {'dummy-package', 'dummy-config'}
	assert apply(container, formula, DISABLED) == {}
	assert not salt(container, 'pkg.version', cron['pkg'])
	assert not salt(container, 'file.directory_exists', '/etc/dummy')
	assert container.run(['systemctl', 'is-active', cron['service']]).stdout.strip() != 'active'
