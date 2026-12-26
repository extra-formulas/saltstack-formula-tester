#!python
"""Tests for the pytest plugin, run in isolated pytest sessions that only collect, or don't need a container.

The sessions load the plugin from this source tree, whether the package is installed or not (see ``PLUGIN_OPTIONS`` in ``conftest.py``). The matrices name platforms of the packaged catalog.
"""

MATRIX = "'3008':\n  osfinger: [Debian-13, Rocky Linux-9]\n'3006':\n  osfinger: Rocky Linux-9\n"
PLATFORM_TEST = 'def test_platform(container):\n\tpass\n'


def test_parametrized_from_the_closest_matrix(pytester):
	"""Tests that need a container run once per matrix entry, from the matrix above the test file."""

	pytester.makefile('.yaml', **{'test-matrix': MATRIX})
	pytester.mkdir('tests')
	(pytester.path / 'tests' / 'test_formula.py').write_text(PLATFORM_TEST)
	result = pytester.runpytest('--collect-only', '-q')
	result.assert_outcomes()
	result.stdout.fnmatch_lines(['tests/test_formula.py::test_platform[[]Debian-13-salt3008[]]', 'tests/test_formula.py::test_platform[[]Rocky Linux-9-salt3008[]]', 'tests/test_formula.py::test_platform[[]Rocky Linux-9-salt3006[]]'])


def test_formula_fixture(pytester):
	"""The formula fixture is the directory holding the matrix."""

	pytester.makefile('.yaml', **{'test-matrix': MATRIX})
	pytester.mkdir('tests')
	(pytester.path / 'tests' / 'test_formula.py').write_text(f'from pathlib import Path\n\ndef test_root(formula):\n\tassert formula == Path({str(pytester.path)!r})\n')
	pytester.runpytest().assert_outcomes(passed=1)


def test_tests_without_a_platform_need_no_matrix(pytester):
	"""Tests that don't use the harness's fixtures run without any matrix."""

	pytester.makepyfile(test_plain='def test_plain():\n\tpass\n')
	pytester.runpytest().assert_outcomes(passed=1)


def test_invalid_matrix_fails_collection(pytester):
	"""An invalid matrix is a collection error, with its problems listed."""

	pytester.makefile('.yaml', **{'test-matrix': "'3008':\n  osfinger: Mint-22\n"})
	pytester.makepyfile(test_formula=PLATFORM_TEST)
	result = pytester.runpytest()
	result.assert_outcomes(errors=1)
	result.stdout.fnmatch_lines(['*3008: osfinger Mint-22:*'])


def test_missing_matrix_fails_collection(pytester):
	"""A test that needs a platform, without any matrix, is a collection error."""

	pytester.makepyfile(test_formula=PLATFORM_TEST)
	result = pytester.runpytest()
	result.assert_outcomes(errors=1)
	result.stdout.fnmatch_lines(['*no test-matrix.yaml found*'])


def test_matrix_option(pytester):
	"""--test-matrix picks the matrix instead of the closest one."""

	pytester.makefile('.yaml', **{'test-matrix': MATRIX})
	pytester.makefile('.yaml', other="'3008':\n  osfinger: Debian-12\n")
	pytester.makepyfile(test_formula=PLATFORM_TEST)
	result = pytester.runpytest('--collect-only', '-q', f'--test-matrix={pytester.path / "other.yaml"}')
	result.stdout.fnmatch_lines(['test_formula.py::test_platform[[]Debian-12-salt3008[]]', '1 test collected*'])
