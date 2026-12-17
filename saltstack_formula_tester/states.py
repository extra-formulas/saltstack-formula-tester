#!python
"""Helpers to read the results of a state run.

They take what :meth:`saltstack_formula_tester.catalog.handlers.Container.apply_state` returns, and give the states by their ID (the name in the SLS file, like ``dummy-config``), in the order they ran.
"""


def changed_states(run):
	"""The states that changed something, or would have (with ``test=True``).

	:param run: the result of a state run
	:type run: dict
	:returns: the changes, by state ID; empty when the run changed nothing
	:rtype: dict
	:raises ValueError: if the run has no state results (it failed to render, or its output wasn't understood): check :func:`failed_states` first
	"""

	changed = {}
	for state_id, result in state_results(run):
		if result.get('changes') or result.get('result') is None:
			changed[state_id] = result.get('changes') or result.get('comment', '')
	return changed


def failed_states(run):
	"""The states that failed, with Salt's explanation, or the reason the run produced no state results.

	:param run: the result of a state run
	:type run: dict
	:returns: the comments of the failed states, by state ID; empty when nothing failed
	:rtype: dict
	"""

	returned = run['return']
	if returned is None:
		return {'<no state results>': run['stderr'].strip() or run['stdout'].strip()}
	if not isinstance(returned, dict):
		return {'<render errors>': '\n'.join(str(error) for error in returned) if isinstance(returned, list) else str(returned)}
	failed = {state_id: result.get('comment', '') for state_id, result in state_results(run) if result.get('result') is False}
	if run['retcode'] and not failed:
		failed['<retcode>'] = f'salt-call exited with status {run["retcode"]}'
	return failed


def state_results(run):
	"""The individual state results of a run, in the order they ran.

	:param run: the result of a state run
	:type run: dict
	:returns: ``(state ID, result)`` pairs
	:rtype: list
	:raises ValueError: if the run has no state results
	"""

	returned = run['return']
	if not isinstance(returned, dict):
		raise ValueError(f'the run has no state results: {failed_states(run)}')
	ordered = sorted(returned.items(), key=lambda item: item[1].get('__run_num__', 0))
	return [(result.get('__id__', key), result) for key, result in ordered]
