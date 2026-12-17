#!python
"""Tests for reading test matrices."""

from pytest import fixture, raises

from saltstack_formula_tester.catalog.resolver import Resolver
from saltstack_formula_tester.matrix import MATRIX_FILE, MatrixError, find_matrix, load_matrix


@fixture
def load(tmp_path, make_catalog):
	"""Load a matrix, given as text, against the test catalog, for amd64."""

	resolver = Resolver(make_catalog())

	def loader(text):
		"""Write the matrix and load it."""

		path = tmp_path / MATRIX_FILE
		path.write_text(text)
		return load_matrix(path, arch='amd64', resolver=resolver)

	return loader


def summary(handlers):
	"""The platform and Salt version of each handler."""

	return [(handler.osfinger, handler.salt_version) for handler in handlers]


def test_versions_and_platforms(load):
	"""Each Salt version is tested on its platforms, in the order the file names them; a single platform needs no list."""

	handlers = load("'3008':\n  osfinger: [Debian-12, Rocky Linux-9]\n'3006.31':\n  osfinger: Rocky Linux-9\n")
	assert summary(handlers) == [('Debian-12', '3008'), ('Rocky Linux-9', '3008'), ('Rocky Linux-9', '3006.31')]


def test_duplicates_run_once(load):
	"""A platform named twice, directly and through an alias, runs once."""

	handlers = load("'3008':\n  osfinger: [Rocky Linux-9, Rocky-9, Rocky Linux-9]\n")
	assert summary(handlers) == [('Rocky Linux-9', '3008')]


def test_unquoted_versions_are_refused(load):
	"""Unquoted Salt versions are numbers to YAML, which loses releases like 3006.30."""

	with raises(MatrixError, match='must be quoted') as error:
		load('3008:\n  osfinger: Debian-12\n3006.30:\n  osfinger: Debian-12\n')
	assert '3006.3 must be quoted' in str(error.value)


def test_reserved_and_unknown_grains(load):
	"""os and os_family are reserved for later; other grains are unknown."""

	with raises(MatrixError) as error:
		load("'3008':\n  os: Debian\n  os_family: RedHat\n  kernel: Linux\n")
	message = str(error.value)
	assert 'by os is not supported yet' in message
	assert 'by os_family is not supported yet' in message
	assert "unknown grain 'kernel'" in message


def test_unsatisfiable_entries_fail(load):
	"""An unknown platform, or a Salt version the platform doesn't allow, is an error, not a skip."""

	with raises(MatrixError) as error:
		load("'3008':\n  osfinger: Mint-22\n'3006':\n  osfinger: Windows-2022Server\n")
	message = str(error.value)
	assert '3008: osfinger Mint-22:' in message
	assert '3006: osfinger Windows-2022Server: Windows-2022Server does not support Salt 3006' in message


def test_malformed_files(load):
	"""Empty files, and versions or grains without usable values, are refused."""

	with raises(MatrixError, match='expected Salt versions'):
		load('')
	with raises(MatrixError, match='expected grains'):
		load("'3008': Debian-12\n")
	with raises(MatrixError, match='non-empty list'):
		load("'3008':\n  osfinger: []\n")
	with raises(MatrixError, match='non-empty list'):
		load("'3008':\n  osfinger: [12]\n")
	with raises(MatrixError, match='not valid YAML'):
		load("'3008': [\n")


def test_find_matrix(tmp_path):
	"""The closest matrix in or above a directory is found; none is an error."""

	(tmp_path / MATRIX_FILE).write_text("'3008':\n  osfinger: Debian-12\n")
	(tmp_path / 'tests' / 'unit').mkdir(parents=True)
	assert find_matrix(tmp_path / 'tests' / 'unit') == tmp_path / MATRIX_FILE
	(tmp_path / MATRIX_FILE).unlink()
	with raises(MatrixError, match='no test-matrix.yaml found'):
		find_matrix(tmp_path / 'tests')
