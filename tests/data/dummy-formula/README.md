# Dummy formula
A small formula, following the extra-formulas conventions, that the harness's own tests apply to real platforms.

It installs cron, writes a configuration file from its values, writes a banner file through its own state and execution modules, and keeps the cron service running. Its values come from `defaults/defaults.yaml`, then `os_family` (package and service names differ between Debian and RedHat), then `osfinger` (one platform gets its own note), then the `dummy` pillar. With `use: false` it removes everything again; without `use` it only reports that it's disabled.

`dummy/defaults/load_config.jinja` is a copy of the one in extra-formulas-common, so the formula depends on nothing else.

## Tests
`test-matrix.yaml` says where the tests run (Salt versions, each mapped to platforms by osfinger), and `tests/` holds them. With the harness installed, `pytest` in this directory runs each test once per matrix entry, in a fresh container, through the harness's pytest plugin.
