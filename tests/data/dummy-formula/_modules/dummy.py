#! python
"""Dummy execution module.
Formats banners for the dummy formula, so the harness can check that custom execution modules are synced.
"""


def banner(text):
	"""Format a banner.

	:param text: the banner's text
	:type text: str
	:returns: the text between asterisks
	:rtype: str
	"""

	return f'*** {text} ***'
