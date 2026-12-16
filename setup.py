#!python
"""A setuptools based setup module.

ToDo:
- Everything
"""

from setuptools import setup

from simplifiedapp import object_metadata

import saltstack_formula_tester

setup(**object_metadata(saltstack_formula_tester))
