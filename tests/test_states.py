#!python
"""Tests for the state result helpers."""

from pytest import raises

from saltstack_formula_tester.states import changed_states, failed_states, state_results


def run(returned, retcode=0):
	"""A state run's result, as Container.apply_state returns it."""

	return {'retcode': retcode, 'return': returned, 'stdout': '', 'stderr': 'boom'}


RESULTS = {
	'file_|-dummy-config_|-/etc/dummy/dummy.conf_|-managed': {'__id__': 'dummy-config', '__run_num__': 1, 'result': True, 'changes': {'diff': 'New file'}, 'comment': 'File updated'},
	'pkg_|-dummy-package_|-cron_|-installed': {'__id__': 'dummy-package', '__run_num__': 0, 'result': True, 'changes': {}, 'comment': 'All specified packages are already installed'},
	'service_|-dummy-service_|-cron_|-running': {'__id__': 'dummy-service', '__run_num__': 2, 'result': False, 'changes': {}, 'comment': 'Service cron failed to start'},
}


def test_state_results_in_run_order():
	"""States come by ID, in the order they ran."""

	assert [state_id for state_id, _ in state_results(run(RESULTS))] == ['dummy-package', 'dummy-config', 'dummy-service']


def test_failed_and_changed():
	"""Failed states and changed states are told apart."""

	assert failed_states(run(RESULTS, retcode=2)) == {'dummy-service': 'Service cron failed to start'}
	assert changed_states(run(RESULTS)) == {'dummy-config': {'diff': 'New file'}}


def test_test_mode_counts_as_changed():
	"""With test=True, a state that would change something (result None) is reported as changed."""

	results = {'file_|-x_|-/x_|-managed': {'__id__': 'x', '__run_num__': 0, 'result': None, 'changes': {}, 'comment': 'The file /x is set to be changed'}}
	assert changed_states(run(results)) == {'x': 'The file /x is set to be changed'}
	assert failed_states(run(results)) == {}


def test_render_errors_and_no_output():
	"""A run without state results reports why, and changed_states refuses it."""

	assert failed_states(run(['Rendering SLS failed'], retcode=1)) == {'<render errors>': 'Rendering SLS failed'}
	assert failed_states(run(None, retcode=1)) == {'<no state results>': 'boom'}
	with raises(ValueError, match='no state results'):
		changed_states(run(['Rendering SLS failed'], retcode=1))


def test_nonzero_exit_without_failed_state():
	"""A nonzero exit is a failure even if no state says so."""

	assert failed_states(run({}, retcode=1)) == {'<retcode>': 'salt-call exited with status 1'}
