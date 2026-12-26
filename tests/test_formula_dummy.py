#!python
"""The dummy formula's own tests, run the way a formula project runs them: ``pytest`` on its directory.

The formula (``tests/data/dummy-formula``) has a ``test-matrix.yaml`` and tests that use the harness's pytest plugin; this checks the whole chain end to end, from the matrix to the containers. The session ID is shared with the nested run, so it reuses the images this session already prepared.
"""

from os import environ
from pathlib import Path
from subprocess import PIPE, STDOUT, run
from sys import executable

from pytest import mark

from saltstack_formula_tester.catalog.handlers import SESSION_ENVIRONMENT, session_id

DUMMY_FORMULA = Path(__file__).parent / 'data' / 'dummy-formula'


@mark.integration
def test_dummy_formula_project(plugin_options):
	"""Every test of the dummy formula passes, on every entry of its matrix."""

	environment = dict(environ)
	environment[SESSION_ENVIRONMENT] = session_id()
	result = run([executable, '-m', 'pytest', '-v', '-p', 'no:cacheprovider'] + plugin_options + [str(DUMMY_FORMULA)], stdout=PIPE, stderr=STDOUT, text=True, env=environment)
	assert result.returncode == 0, result.stdout
	assert ' 12 passed' in result.stdout.splitlines()[-1], result.stdout
