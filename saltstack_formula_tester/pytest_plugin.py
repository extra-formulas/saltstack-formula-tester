#!python
"""pytest plugin: run a formula's tests on the platforms of its test matrix.

Installing this package registers the plugin, so a formula project only needs a ``test-matrix.yaml`` (see :mod:`saltstack_formula_tester.matrix`) and tests that ask for these fixtures:

- ``container``: a fresh, running container of one platform with one Salt version, removed after the test. A test that asks for it runs once per entry of the matrix, with ids like ``[Debian-13-salt3008]``;
- ``salt_platform``: the handler of that platform and Salt version (its ``osfinger``, ``salt_version`` and ``arch``);
- ``formula``: the formula's directory, ready for ``container.apply_formula(formula, pillar=...)``.

The matrix that applies to a test is the closest ``test-matrix.yaml`` in the test file's directory or above it, so a formula's root holds it and its tests can live anywhere below. ``--test-matrix`` points at another one. An invalid matrix fails the collection of the tests that need it, with every problem listed.
"""

from pathlib import Path

from pytest import fixture

from .matrix import find_matrix, load_matrix

LOADED_MATRICES = {}


def pytest_addoption(parser):
	"""Add the plugin's command line option."""

	group = parser.getgroup('saltstack-formula-tester')
	group.addoption('--test-matrix', default=None, help='the test-matrix.yaml to use, instead of the closest one above each test file')


def matrix_file(config, test_path):
	"""The matrix file that applies to a test file.

	:param config: pytest's configuration
	:type config: pytest.Config
	:param test_path: the test file
	:type test_path: pathlib.Path
	:returns: the matrix file
	:rtype: pathlib.Path
	:raises MatrixError: if there's none
	"""

	option = config.getoption('test_matrix')
	if option is not None:
		return Path(option).resolve()
	return find_matrix(test_path.parent)


def matrix_handlers(path):
	"""The handlers of a matrix file, read once per session.

	:param path: the matrix file
	:type path: pathlib.Path
	:returns: the handlers
	:rtype: list
	:raises MatrixError: if the matrix is invalid
	"""

	if path not in LOADED_MATRICES:
		LOADED_MATRICES[path] = load_matrix(path)
	return LOADED_MATRICES[path]


def pytest_generate_tests(metafunc):
	"""Run each test that needs a platform once per entry of its matrix."""

	if 'salt_platform' not in metafunc.fixturenames:
		return
	handlers = matrix_handlers(matrix_file(metafunc.config, metafunc.definition.path))
	ids = [f'{handler.osfinger}-salt{handler.salt_version}' for handler in handlers]
	metafunc.parametrize('salt_platform', handlers, ids=ids, scope='function')


@fixture
def formula(request):
	"""The formula's directory: where its test matrix is.

	:returns: the formula's root directory
	:rtype: pathlib.Path
	"""

	return matrix_file(request.config, request.path).parent


@fixture
def container(salt_platform):
	"""A fresh, running container of the platform under test, removed afterwards.

	:returns: the running container
	:rtype: saltstack_formula_tester.catalog.handlers.Container
	"""

	with salt_platform.start() as started:
		yield started

