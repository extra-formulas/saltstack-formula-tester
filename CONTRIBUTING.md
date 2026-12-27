## Code style

We follow the code conventions for [Full-Python](https://github.com/Full-Python/.github/blob/master/CONTRIBUTING.md)

## Adding a platform

### Containers or VMs

A platform can be a container only when both hold:

- an official base image for it can be pulled from a registry. Take it from the first of these that carries the release:
  1. the ECR mirror of Docker's official images (`public.ecr.aws/docker/library`);
  2. the distribution's own registry (Canonical's is `public.ecr.aws/ubuntu/ubuntu`);
  3. Docker's official images on Docker Hub (`docker.io/library`), the last resort. The ECR mirror drops old releases that Docker Hub still has (Ubuntu 16.10 to 19.10, for some); the images are the same, their digests match.

  A system without one goes to the VM backend: the harness doesn't assemble root filesystems of its own (with `debootstrap`, from cloud image archives, or otherwise);
- its systemd can run on cgroup v2 (see below).

Anything else is VM territory.

### systemd and cgroup v2

Hosts are expected to run cgroup v2 only (the unified hierarchy, `/sys/fs/cgroup` of type `cgroup2fs`), as current distributions and kernels do. systemd as PID 1 in a container needs to support it:

| systemd | Release tried | On a cgroup v2 host |
|---|---|---|
| 215 | Debian 8 | doesn't boot |
| 229 | Ubuntu 16.04, Fedora 24 | doesn't boot |
| 231 | Ubuntu 16.10, Fedora 25 | boots clean, Salt works |
| 232 | Debian 9 | boots clean, Salt works |
| 237 | Ubuntu 18.04 | boots clean, Salt works |

So **systemd 231 or newer** can be a container; anything older can't. Check the systemd version a release ships before trying it as a container.

An older systemd stops at its first step, needing the cgroup v1 `name=systemd` hierarchy:

```
Failed to mount cgroup at /sys/fs/cgroup/systemd: Operation not permitted
Failed to mount API filesystems, freezing.
```

It stays PID 1 but never comes up (`systemctl` gets no D-Bus connection, or reports `offline`). Giving it a v1 hierarchy would take a privileged container or changes to the host, which the harness doesn't make, and kernels are dropping cgroup v1. Such releases go to the VM backend.

### Old releases

What came up while adding old releases, and is likely to again:

- **Archived repositories.** Once a release leaves LTS, its packages move off the main mirrors (to `archive.debian.org`, `old-releases.ubuntu.com`, `vault.centos.org`), while its last base image still points at the old ones. Sometimes the indexes stay but the packages are gone, so `apt-get update` works and installs fail with 404. Point the sources at the archive before the first `apt-get update` (or `dnf` run), and check which suites the archive really holds: some are gone even there (`stretch-updates`, `jessie-updates`). The move can come months after the end of life (Ubuntu 25.04 was still on the main mirrors in December 2026), so a definition that works today can break when its release is moved: it then needs the rewrite too.
- **Old apt.** apt before 1.5 has no built-in https: install `apt-transport-https` with curl. apt before 1.4 doesn't take an ASCII-armored (`.asc`) key in `Signed-By`, and reports the Salt packages as unauthenticated: convert it with `gpg --dearmor`. apt before 1.1 can't read deb822 `.sources` files at all.
- **Single-architecture images.** Official images from before multi-architecture tags (Ubuntu 16.10's, for one) are amd64 only under `library`; other architectures have their own repositories (`arm64v8/ubuntu`). A `FROM` can't map `TARGETARCH` to those names, and Docker's classic builder pulls every stage, so a stage per architecture fails too. Such a platform is limited to amd64 in `catalog.yaml`.
- **Units that don't exist yet.** `systemctl disable` fails on a unit the release doesn't ship (`apt-daily-upgrade.timer` and `motd-news.timer` are missing from Ubuntu 16.10, for one). Disable only what's there.
- **Units that can't work in a container.** Ubuntu's systemd up to 20.04 ships `ondemand.service`, which sets the host's CPU governor. It's skipped only when systemd knows it runs in a container, which Docker doesn't tell it; it fails there, so it's masked. On Ubuntu 19.04 and 19.10 (systemd 240 and 242), `systemd-resolved.service` can't set up its sandbox in a container (`status=226/NAMESPACE`) and is masked too; name resolution doesn't need it, as the engine provides `resolv.conf`.
