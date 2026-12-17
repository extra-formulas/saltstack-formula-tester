#! python
"""Dummy state module.
Writes banner files for the dummy formula, through the dummy execution module, so the harness can check that custom state modules are synced.
"""

from pathlib import Path


def banner(name, text):
	"""Make sure a file holds the banner for a text.

	:param name: the file's path
	:type name: str
	:param text: the banner's text
	:type text: str
	"""

	ret = {
		'name': name,
		'result': False,
		'changes': {},
		'comment': '',
	}
	path = Path(name)
	wanted = __salt__['dummy.banner'](text) + '\n'
	current = path.read_text() if path.is_file() else None
	if current == wanted:
		ret['result'] = True
		ret['comment'] = f'{name} already holds the banner'
		return ret
	ret['changes'] = {'old': current, 'new': wanted}
	if __opts__['test']:
		ret['result'] = None
		ret['comment'] = f'{name} would be written'
		return ret
	path.write_text(wanted)
	ret['result'] = True
	ret['comment'] = f'{name} written'
	return ret
