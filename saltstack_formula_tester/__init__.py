"""A test harness for SaltStack formulas.
This module tries to replace Test Kitchen, InSpec and the Ruby toolchain with a Python test harness.
"""

__version__ = '0.0.1'

from .catalog import osfinger, purge_builds
