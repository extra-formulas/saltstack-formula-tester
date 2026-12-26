"""A test harness for SaltStack formulas.

It replaces Test Kitchen, InSpec and the Ruby toolchain with pytest. Your formula's tests are plain Python. The harness runs each one on every platform and Salt version you list, each time in a fresh container with systemd running and Salt installed, applying the formula masterless with `salt-call --local`.
"""

__version__ = '0.1.0.dev2'

from .catalog import osfinger, purge_builds
