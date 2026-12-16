#!python
"""
"""

from simplifiedapp import main

try:
	import saltstack_formula_tester
except ModuleNotFoundError:
	import __init__ as saltstack_formula_tester

main(saltstack_formula_tester)
