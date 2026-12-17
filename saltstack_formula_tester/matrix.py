#!python
"""Test matrix: where a project's tests run.

A project declares its test matrix in a ``test-matrix.yaml`` file at its root. Its top-level keys are Salt versions, each mapped to the platforms to test that version on, chosen by grain::

	'3008':
	  osfinger: [Debian-13, Rocky Linux-9]
	'3006.31':
	  osfinger: Rocky Linux-9

A Salt version is a major version (the latest release of that line) or an exact release, and must be quoted: unquoted, YAML reads ``3008`` as a number and ``3006.30`` as the number 3006.3. A grain's value is a single platform or a list of them.

Only the ``osfinger`` grain is supported for now; ``os`` and ``os_family`` are reserved for later. The matrix is taken as written: an entry the catalog can't satisfy (an unknown platform, a Salt version the platform doesn't allow) is an error, never quietly skipped or replaced, since what to do about it is the project's call. Entries that lead to the same platform and Salt version run once.
"""

from pathlib import Path

from yaml import YAMLError, safe_load

from .catalog import osfinger

MATRIX_FILE = 'test-matrix.yaml'
RESERVED_SELECTORS = ('os', 'os_family')
SELECTORS = ('osfinger',)


class MatrixError(ValueError):
	"""A test matrix is missing, malformed, or asks for something the catalog can't provide."""


def find_matrix(start):
	"""Find the test matrix that applies to a path: the closest one in it or above it.

	:param start: where to start looking: a test file, or a directory
	:type start: pathlib.Path or str
	:returns: the matrix file
	:rtype: pathlib.Path
	:raises MatrixError: if there's none up to the filesystem root
	"""

	start = Path(start).resolve()
	for directory in [start] + list(start.parents):
		candidate = directory / MATRIX_FILE
		if candidate.is_file():
			return candidate
	raise MatrixError(f'no {MATRIX_FILE} found in {start} or any directory above it')


def load_matrix(path, kind=None, arch=None, resolver=None):
	"""Read a test matrix and turn it into the handlers to test with.

	Every problem in the file is reported at once, in a single error.

	:param path: the matrix file
	:type path: pathlib.Path or str
	:param kind: passed to the :func:`~saltstack_formula_tester.catalog.osfinger` factory: ``None`` means a container when the platform has one
	:type kind: str or None
	:param arch: passed to the factory: ``None`` means this machine's architecture
	:type arch: str or None
	:param resolver: passed to the factory: ``None`` means the catalog shipped with this package
	:type resolver: saltstack_formula_tester.catalog.resolver.Resolver or None
	:returns: one handler per platform and Salt version, in the order the file first names them
	:rtype: list
	:raises MatrixError: if the file is missing, malformed, or any entry can't be satisfied
	"""

	path = Path(path)
	try:
		content = safe_load(path.read_text())
	except OSError as error:
		raise MatrixError(f'{path}: unable to read it: {error}') from error
	except YAMLError as error:
		raise MatrixError(f'{path}: not valid YAML: {error}') from error
	if not isinstance(content, dict) or not content:
		raise MatrixError(f'{path}: expected Salt versions as keys, each mapped to the platforms to test it on')

	problems = []
	handlers = []
	for salt_version, selectors in content.items():
		if not isinstance(salt_version, str):
			problems.append(f'Salt version {salt_version!r} must be quoted (like \'{salt_version}\'): unquoted, YAML reads it as a number, and a release like 3006.30 would become 3006.3')
			continue
		if not isinstance(selectors, dict) or not selectors:
			problems.append(f'{salt_version}: expected grains (like osfinger) mapped to the platforms to test on')
			continue
		for grain, values in selectors.items():
			if grain in RESERVED_SELECTORS:
				problems.append(f'{salt_version}: selecting platforms by {grain} is not supported yet; use osfinger')
				continue
			if grain not in SELECTORS:
				problems.append(f'{salt_version}: unknown grain {grain!r}; supported: {", ".join(SELECTORS)}')
				continue
			if isinstance(values, str):
				values = [values]
			if not isinstance(values, list) or not values or not all(isinstance(value, str) for value in values):
				problems.append(f'{salt_version}: {grain} must be a platform name or a non-empty list of them')
				continue
			for value in values:
				factory_parameters = {
					'name': value,
					'salt_version': salt_version,
					'kind': kind,
					'arch': arch,
					'resolver': resolver,
				}
				try:
					handler = osfinger(**factory_parameters)
				except (LookupError, ValueError) as error:
					problems.append(f'{salt_version}: {grain} {value}: {error}')
					continue
				if handler not in handlers:
					handlers.append(handler)
	if problems:
		raise MatrixError(f'{path}:\n' + '\n'.join(f'- {problem}' for problem in problems))
	return handlers
