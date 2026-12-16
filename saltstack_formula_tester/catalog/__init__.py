#!python
"""Platform catalog.

The factories in this module turn a request (a platform, plus optional Salt version, kind and architecture) into a ready-to-use handler. They are the only place where requests are interpreted: they apply the defaults, check the request against the catalog data from the :mod:`~saltstack_formula_tester.catalog.resolver`, choose between a container and a VM, and create the matching handler from :mod:`~saltstack_formula_tester.catalog.handlers`.
"""

from functools import cache
from platform import machine
from re import fullmatch

from .handlers import ContainerHandler, VMHandler, purge_builds
from .resolver import Resolver

HANDLERS = {
	'container': ContainerHandler,
	'vm': VMHandler,
}
KIND_PREFERENCE = ('container', 'vm')
MACHINE_TO_ARCH = {
	'aarch64': 'arm64',
	'amd64': 'amd64',
	'arm64': 'arm64',
	'x86_64': 'amd64',
}
SALT_VERSION_PATTERN = r'\d+(\.\d+)*'


@cache
def default_resolver():
	"""The resolver for the catalog shipped with this package.

	It's created on first use and reused afterwards.

	:returns: the resolver of the packaged catalog
	:rtype: saltstack_formula_tester.catalog.resolver.Resolver
	"""

	return Resolver()


def host_arch():
	"""The architecture of this machine, in OCI terms.

	:returns: ``amd64``, ``arm64``, or the lowercased machine name if it has no OCI equivalent here
	:rtype: str
	"""

	name = machine().lower()
	return MACHINE_TO_ARCH.get(name, name)


def osfinger(name, salt_version=None, kind=None, arch=None, resolver=None):
	"""Get a handler for a specific platform.

	:param name: the platform's osfinger (like ``'Debian-12'``) or one of its aliases
	:type name: str
	:param salt_version: the Salt version to install, used as given: a major version (``'3007'``, the latest 3007.x) or an exact release (``'3007.18'``); ``None`` means the catalog's default major version
	:type salt_version: str or None
	:param kind: ``'container'`` or ``'vm'``; ``None`` means a container when the platform has one, otherwise a VM
	:type kind: str or None
	:param arch: the architecture, in OCI terms (``amd64``, ``arm64``); ``None`` means this machine's
	:type arch: str or None
	:param resolver: the catalog to use; ``None`` means the one shipped with this package
	:type resolver: saltstack_formula_tester.catalog.resolver.Resolver or None
	:returns: a handler configured for the request
	:rtype: saltstack_formula_tester.catalog.handlers.Handler
	:raises LookupError: if the platform is unknown
	:raises ValueError: if the platform doesn't support the requested Salt version, kind or architecture
	"""

	if resolver is None:
		resolver = default_resolver()
	record = resolver.lookup(name)

	if salt_version is None:
		salt_version = resolver.default_salt
	salt_version = str(salt_version)
	if not fullmatch(SALT_VERSION_PATTERN, salt_version):
		raise ValueError(f'invalid Salt version {salt_version!r}; expected a major version like 3008 or a release like 3008.6')
	salt_major = salt_version.split('.')[0]
	if salt_major not in record['salt']:
		raise ValueError(f'{record["osfinger"]} does not support Salt {salt_major}; supported: {", ".join(record["salt"])}')

	if arch is None:
		arch = host_arch()
	if arch not in record['arch']:
		raise ValueError(f'{record["osfinger"]} does not support architecture {arch}; supported: {", ".join(record["arch"])}')

	if kind is None:
		kind = next(candidate for candidate in KIND_PREFERENCE if candidate in record['definitions'])
	elif kind not in HANDLERS:
		raise ValueError(f'unknown kind {kind!r}; valid kinds: {", ".join(HANDLERS)}')
	elif kind not in record['definitions']:
		raise ValueError(f'{record["osfinger"]} has no {kind} definition; available: {", ".join(record["definitions"])}')

	handler_parameters = {
		'osfinger': record['osfinger'],
		'definition': record['definitions'][kind],
		'salt_version': salt_version,
		'arch': arch,
	}
	return HANDLERS[kind](**handler_parameters)
