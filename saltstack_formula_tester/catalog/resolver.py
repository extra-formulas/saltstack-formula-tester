#!python
"""Catalog data access.

The resolver reads one catalog: a ``catalog.yaml`` file and a ``platforms`` directory next to it. Each directory in ``platforms`` is named after a Salt ``osfinger`` grain value, spaces included, and holds the definitions that can produce that platform: a ``Containerfile``, a ``vm`` directory, or both. The directory listing is the only record of which platforms exist; ``catalog.yaml`` only holds data about them (the default Salt major version, default settings, per-platform overrides and aliases).

Salt versions in the catalog are major versions only, like ``'3008'``.

The resolver doesn't interpret requests. Applying defaults and choosing between a container and a VM is the job of the factory in :mod:`saltstack_formula_tester.catalog`.
"""

from difflib import get_close_matches
from pathlib import Path

from yaml import safe_load

CATALOG_FILE_NAME = 'catalog.yaml'
DEFAULT_ROOT = Path(__file__).parent / 'data'
DEFINITIONS = {
	'container': 'Containerfile',
	'vm': 'vm',
}
OVERRIDE_KEYS = ('arch', 'salt')
PLATFORMS_DIR_NAME = 'platforms'


class Resolver:
	"""Access to the data of one catalog.

	The whole catalog is read and validated when the instance is created, so any error in the data shows up at once and names the catalog file.

	:param root: directory holding ``catalog.yaml`` and the ``platforms`` directory
	:type root: pathlib.Path or str
	:raises ValueError: if the catalog data is inconsistent or malformed
	"""

	def __init__(self, root=DEFAULT_ROOT):
		"""Magic initialization method."""

		self.root = Path(root)
		self.catalog_file = self.root / CATALOG_FILE_NAME
		self.platforms_dir = self.root / PLATFORMS_DIR_NAME
		with self.catalog_file.open() as catalog_fd:
			data = safe_load(catalog_fd)
		if not isinstance(data, dict):
			self._fail('the top level must be a mapping')
		self.platforms = self._scan_platforms()
		self.defaults = self._parse_settings(data.get('defaults'), 'defaults', required=True)
		self.default_salt = self._parse_default_salt(data.get('salt_default'))
		self.overrides = self._parse_overrides(data.get('platforms'))
		self.aliases = self._parse_aliases(data.get('aliases'))

	def __repr__(self):
		"""Magic representation method."""

		return f'{type(self).__name__}({str(self.root)!r})'

	def _fail(self, message):
		"""Raise a data error that names the catalog file.

		:param message: what is wrong
		:type message: str
		:raises ValueError: always
		"""

		raise ValueError(f'{self.catalog_file}: {message}')

	def _parse_aliases(self, aliases):
		"""Validate the ``aliases`` section.

		Only ``osfinger`` aliases exist for now. Each maps a name, as Salt may report it, to the platform directory that holds it.

		:param aliases: the raw ``aliases`` section
		:type aliases: dict or None
		:returns: a mapping of alias to canonical osfinger
		:rtype: dict
		"""

		if aliases is None:
			return {}
		if not isinstance(aliases, dict):
			self._fail('"aliases" must be a mapping')
		unknown_sections = set(aliases) - {'osfinger'}
		if unknown_sections:
			self._fail(f'unknown alias sections: {", ".join(sorted(unknown_sections))}')
		osfinger_aliases = aliases.get('osfinger') or {}
		if not isinstance(osfinger_aliases, dict):
			self._fail('"aliases.osfinger" must be a mapping')
		result = {}
		for alias, canonical in osfinger_aliases.items():
			alias, canonical = str(alias), str(canonical)
			if alias in self.platforms:
				self._fail(f'alias {alias!r} is also a platform directory')
			if canonical not in self.platforms:
				self._fail(f'alias {alias!r} points to {canonical!r}, which is not a platform directory')
			result[alias] = canonical
		return result

	def _parse_default_salt(self, default_salt):
		"""Validate ``salt_default``: the Salt major version used when a request doesn't name one.

		:param default_salt: the raw ``salt_default`` value
		:type default_salt: str or int or None
		:returns: the default Salt major version
		:rtype: str
		"""

		if default_salt is None:
			self._fail('"salt_default" is missing')
		default_salt = str(default_salt)
		if default_salt not in self.defaults['salt']:
			self._fail(f'"salt_default" ({default_salt!r}) is not one of "defaults.salt"')
		return default_salt

	def _parse_overrides(self, overrides):
		"""Validate the ``platforms`` section: per-platform overrides of the defaults.

		:param overrides: the raw ``platforms`` section
		:type overrides: dict or None
		:returns: a mapping of osfinger to its validated settings
		:rtype: dict
		"""

		if overrides is None:
			return {}
		if not isinstance(overrides, dict):
			self._fail('"platforms" must be a mapping')
		result = {}
		for osfinger, settings in overrides.items():
			osfinger = str(osfinger)
			if osfinger not in self.platforms:
				self._fail(f'"platforms" has an entry for {osfinger!r}, which is not a platform directory')
			result[osfinger] = self._parse_settings(settings, f'platforms.{osfinger}', required=False)
		return result

	def _parse_settings(self, settings, where, required):
		"""Validate a set of platform settings (``salt`` and ``arch`` lists).

		:param settings: the raw settings
		:type settings: dict or None
		:param where: where the settings are in the file, for error messages
		:type where: str
		:param required: whether every setting must be present
		:type required: bool
		:returns: the validated settings, as lists of strings
		:rtype: dict
		"""

		if settings is None:
			settings = {}
		if not isinstance(settings, dict):
			self._fail(f'"{where}" must be a mapping')
		unknown = set(settings) - set(OVERRIDE_KEYS)
		if unknown:
			self._fail(f'"{where}" has unknown keys: {", ".join(sorted(unknown))}')
		result = {}
		for key in OVERRIDE_KEYS:
			if key not in settings:
				if required:
					self._fail(f'"{where}.{key}" is missing')
				continue
			values = settings[key]
			if not isinstance(values, list) or not values:
				self._fail(f'"{where}.{key}" must be a non-empty list')
			result[key] = [str(value) for value in values]
		for major in result.get('salt', []):
			if not major.isdigit():
				self._fail(f'"{where}.salt" lists {major!r}, which is not a Salt major version')
		return result

	def _scan_platforms(self):
		"""List the platform directories and the definitions each one holds.

		:returns: a mapping of osfinger to a mapping of kind to definition path
		:rtype: dict
		"""

		if not self.platforms_dir.is_dir():
			self._fail(f'no platforms directory at {self.platforms_dir}')
		platforms = {}
		for entry in sorted(self.platforms_dir.iterdir()):
			if not entry.is_dir() or entry.name.startswith('.'):
				continue
			definitions = {kind: entry / name for kind, name in DEFINITIONS.items() if (entry / name).exists()}
			if not definitions:
				self._fail(f'platform directory {entry.name!r} has no definition ({", ".join(DEFINITIONS.values())})')
			platforms[entry.name] = definitions
		return platforms

	def lookup(self, name):
		"""Find a platform by osfinger.

		The name goes through the aliases first; the record always carries the canonical osfinger, which is the name of the platform directory.

		:param name: an osfinger, or one of its aliases
		:type name: str
		:returns: the platform record: ``osfinger``, ``path``, ``definitions`` (kind to path), and the ``salt`` and ``arch`` lists that apply to it
		:rtype: dict
		:raises LookupError: if the name matches no platform
		"""

		canonical = self.aliases.get(name, name)
		if canonical not in self.platforms:
			candidates = list(self.platforms) + list(self.aliases)
			suggestions = get_close_matches(name, candidates, n=3)
			message = f'unknown osfinger {name!r}'
			if suggestions:
				message += f'; did you mean: {", ".join(suggestions)}?'
			raise LookupError(message)
		settings = dict(self.defaults)
		settings.update(self.overrides.get(canonical, {}))
		record = {
			'osfinger': canonical,
			'path': self.platforms_dir / canonical,
			'definitions': dict(self.platforms[canonical]),
			'salt': list(settings['salt']),
			'arch': list(settings['arch']),
		}
		return record
