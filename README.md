# saltstack-formula-tester
A test harness for SaltStack formulas.

It replaces Test Kitchen, InSpec and the Ruby toolchain with pytest. Your formula's tests are plain Python. The harness runs each one on every platform and Salt version you list, each time in a fresh container with systemd running and Salt installed, applying the formula masterless with `salt-call --local`.

> **Status: alpha.** The interfaces may still change between releases.

## Requirements
- A Linux host. Other host systems aren't supported.
- Python 3.10 or later.
- A container engine: [Podman](https://podman.io/) (preferred; rootless works) or Docker. The harness uses the first one that works, in that order, through its command line.
- Network access the first time you test a platform, to pull its base image and install Salt from the official Salt repositories.

With Docker, the containers share the host's cgroup namespace (`--cgroupns=host`, with `/sys/fs/cgroup` mounted read-write), because systemd needs it to boot. Podman handles this itself (`--systemd=always`).

## Install
In your formula's repository, install the harness and pytest, ideally in a virtual environment:

```sh
python3 -m venv venv
venv/bin/pip install saltstack-formula-tester pytest
```

Installing the package also registers its pytest plugin. There's nothing to add to `conftest.py`.

To pin it with your formula's other test tools, add it to the file you already use, for example `requirements-test.txt`:

```
pytest
saltstack-formula-tester
```

## Set up your formula
The harness expects the usual formula layout: one top-level directory per formula module (holding an `init.sls`), and optional `_modules`, `_states` and other `_<type>` directories of custom Salt modules. Add a test matrix at the repository's root and a directory for your tests:

```
my-formula/
├── my/
│   ├── init.sls
│   └── ...
├── _modules/          (optional)
├── _states/           (optional)
├── test-matrix.yaml
└── tests/
    └── test_my.py
```

Only the module directories and the `_<type>` directories are copied into the container (under `/srv/salt`). Documentation, tests and CI files stay out.

### The test matrix
`test-matrix.yaml` says where the tests run. Its top-level keys are Salt versions, each mapped to the platforms to test it on, by their `osfinger` grain:

```yaml
'3008':
  osfinger: [Debian-13, Ubuntu-24.04, Rocky Linux-9]
'3006':
  osfinger: Rocky Linux-9
'3007.10':
  osfinger: Debian-12
```

- A Salt version is either a major version (`'3008'`, meaning its latest release when the image is built) or an exact release (`'3007.10'`). Only 3006, 3007 and 3008 are supported.
- **Quote the versions.** Unquoted, YAML reads `3008` as a number and `3006.30` as `3006.3`, and the harness refuses them.
- A platform is one `osfinger` value or a list of them, written exactly as Salt reports it (spaces included).
- The matrix is taken as written. An unknown platform, or a Salt version a platform doesn't support, fails the test collection with every problem listed. Nothing is quietly skipped or replaced. An entry listed twice runs once.
- Only `osfinger` is supported for now. `os` and `os_family` are reserved for later.

Each test uses the closest `test-matrix.yaml` in its directory or above it, so keep the matrix at the formula's root: the `formula` fixture is the directory that holds it. `pytest --test-matrix PATH` uses another file.

### Platforms
Container images are available for these platforms (`osfinger` values), on `amd64` and `arm64`, each with Salt 3006, 3007 and 3008:

- **RedHat family:** AlmaLinux-8, AlmaLinux-9, AlmaLinux-10, Alibaba Cloud Linux-3, Amazon Linux-2023, CentOS Stream-8, CentOS Stream-9, CentOS Stream-10, Fedora-25, Fedora-26, Fedora-27, Fedora-28, Fedora-29, Fedora-30, Fedora-31, Fedora-32, Fedora-33, Fedora-34, Fedora Linux-35, Fedora Linux-36, Fedora Linux-37, Fedora Linux-38, Fedora Linux-39, Fedora Linux-40, Fedora Linux-41, Fedora Linux-42, Fedora Linux-43, Fedora Linux-44, Fedora Linux-45, MIRACLE LINUX-8, MIRACLE LINUX-9, OpenCloudOS-9, openEuler-20, openEuler-22, openEuler-24, openEuler-26, Oracle Linux Server-8, Oracle Linux Server-9, Oracle Linux Server-10, Red Hat Enterprise Linux-8, Red Hat Enterprise Linux-9, Red Hat Enterprise Linux-10, Rocky Linux-8, Rocky Linux-9, Rocky Linux-10, TencentOS Server-4
- **Debian family:** Debian-9, Debian-10, Debian-11, Debian-12, Debian-13, Deepin-25, openKylin-3, Parrot Security-7, Ubuntu-16.10, Ubuntu-17.04, Ubuntu-17.10, Ubuntu-18.04, Ubuntu-18.10, Ubuntu-19.04, Ubuntu-19.10, Ubuntu-20.04, Ubuntu-20.10, Ubuntu-21.04, Ubuntu-21.10, Ubuntu-22.04, Ubuntu-22.10, Ubuntu-23.04, Ubuntu-23.10, Ubuntu-24.04, Ubuntu-24.10, Ubuntu-25.04, Ubuntu-25.10, Ubuntu-26.04, Ubuntu-26.10

Fedora-25 and Ubuntu-16.10 are the exceptions: their only images have no arm64 variant, so they are available on `amd64` only.

Red Hat Enterprise Linux is tested with Red Hat's freely available UBI images, which hold only a subset of RHEL's packages. A formula that needs packages outside that subset can't be tested on RHEL yet.

## Write the tests
A test asks for these fixtures, and the plugin does the rest:

| Fixture | What it is |
|---|---|
| `container` | A fresh, running container of one platform with one Salt version, removed after the test. A test that asks for it runs once per matrix entry, with IDs like `test_installed[Debian-13-salt3008]`. |
| `formula` | The formula's directory, ready to pass to `container.apply_formula()`. |
| `salt_platform` | The platform under test: its `osfinger`, `salt_version` and `arch`. |

The container offers:

- `apply_formula(formula, pillar=None, test=False, state=None)`: copy the formula in, sync its custom modules, and apply it. `pillar` is a dict, given inline, so every call brings its own and no pillar files or top file are involved. `test=True` only reports what would change. A formula with several modules needs `state`, such as `'my'` or `'my.config'`.
- `apply_state(state, pillar=None, test=False)`: apply a state of a formula that's already installed.
- `salt_call(arguments)`: run any `salt-call --local` command, like `['pkg.version', 'bind9']`. It returns a dict with `retcode`, `return` (the parsed JSON result), `stdout` and `stderr`.
- `run(command, input_text=None)`: run a command as root. It returns a `subprocess.CompletedProcess`. A failing command is not an error, so check `returncode`.
- `put_files(source, destination)`: copy a local file or directory into the container.

`saltstack_formula_tester.states` reads the result of a state run:

- `failed_states(run)`: the states that failed, with Salt's comment, by state ID. Render errors and a run that produced no state results show up here too. Empty means success.
- `changed_states(run)`: the states that changed something (or would have, with `test=True`), by state ID. Empty means nothing changed.

A typical test file:

```python
from saltstack_formula_tester.states import changed_states, failed_states

PILLAR = {'my': {'enabled': True, 'port': 8080}}


def salt(container, *arguments):
	"""The result of an execution module call in the container, which must succeed."""

	result = container.salt_call(list(arguments))
	assert result['retcode'] == 0, result
	return result['return']


def test_installed(container, formula):
	"""The formula applies cleanly, a second run changes nothing, and the service is up."""

	run = container.apply_formula(formula, pillar=PILLAR)
	assert failed_states(run) == {}

	again = container.apply_formula(formula, pillar=PILLAR)
	assert changed_states(again) == {}

	assert salt(container, 'service.status', 'my-service') is True
	assert 'port = 8080' in salt(container, 'file.read', '/etc/my/my.conf')


def test_dry_run(container, formula):
	"""With test=True, nothing is changed."""

	run = container.apply_formula(formula, pillar=PILLAR, test=True)
	assert failed_states(run) == {}
	assert not salt(container, 'file.file_exists', '/etc/my/my.conf')
```

Salt's own execution modules (`pkg.version`, `service.status`, `file.read`, …) are the easiest portable way to check the result, since they hide package-manager and init-system differences. For anything else, use `container.run()`. To check values that depend on the platform, read a grain (`salt(container, 'grains.get', 'os_family')`) or use `salt_platform.osfinger`.

## Run the tests
From the formula's root:

```sh
venv/bin/pytest -v
```

The first run on a platform builds its image, which takes a few minutes. Later sessions reuse the image after updating it in place (the platform's packages get upgraded), and rebuild it from scratch only when it has grown too much or the harness's definition for it has changed. Within a session, every test uses the same image.

To run only some entries of the matrix, select them by test ID with `-k`, for example `pytest -k Debian-13`.

## Clean up
Images and containers made by the harness carry its labels, and stay on the host between runs so later runs are faster. To remove them:

```sh
venv/bin/python -m saltstack_formula_tester purge_builds
venv/bin/python -m saltstack_formula_tester purge_builds --osfinger 'Rocky Linux-9'
```

Only what the harness created is removed: base images it pulled, and anything else on the host, stay. A running container (and its image) is kept unless you add `--force`. Don't purge while tests are running.

## Not available yet
- Virtual machines (libvirt/KVM), for platforms that can't run in a container, such as Windows, desktop distributions and very old releases.
- Platform families other than RedHat and Debian, such as SUSE and Arch.
- Choosing platforms in the matrix by `os` or `os_family`.
- Pillar from files, and Salt versions older than 3006.

## Contributing
See [CONTRIBUTING.md](CONTRIBUTING.md).
