# apple-silicon-kernel-plus-utilities

User-space utilities for Apple silicon Macs running Linux with the
[apple-silicon-kernel-plus](https://github.com/aquarat/apple-silicon-kernel-plus) kernel and
drivers. Each utility lives in its own directory with its own README and tests.

**Unofficial.** This project is not affiliated with or endorsed by Asahi Linux, Fedora or Apple.
Do not report bugs from these tools to Asahi Linux or Fedora; report them here.

## Utilities

| Directory | What it is |
|---|---|
| [`astop/`](astop/) | `astop` (apple-silicon-top): a mactop-like terminal dashboard. CPU clusters and frequencies, Neural Engine and GPU use (device-wide and per process, from DRM fdinfo), SMC power and sensors, memory and pressure, network and disk, history sparklines and a sortable top-processes table. One stdlib-only Python 3 file; no root needed for the default view; under 1 % of one core at a 1 s refresh. |

astop works on any Asahi kernel; the Neural Engine rows need the kernel-plus ANE driver, and the
per-process GPU and ANE figures need drivers that print the standard `drm-engine-*` fdinfo keys.

## Install

Fedora Asahi Remix 44 (aarch64): the utilities are built in the
[aquarat/apple-silicon-kernel-plus](https://copr.fedorainfracloud.org/coprs/aquarat/apple-silicon-kernel-plus/)
COPR project. That project also carries an experimental kernel, Mesa and QEMU builds that
replace Fedora's when the repository is enabled, so if you only want the utilities, limit the
repository to them:

```
sudo dnf copr enable aquarat/apple-silicon-kernel-plus
sudo dnf config-manager setopt copr:copr.fedorainfracloud.org:aquarat:apple-silicon-kernel-plus.includepkgs=astop
sudo dnf install astop
```

Or install the package file alone (no repository, so no automatic updates): download
`astop-<version>.noarch.rpm` from the project's
[builds](https://copr.fedorainfracloud.org/coprs/aquarat/apple-silicon-kernel-plus/package/astop/)
and run `sudo dnf install ./astop-<version>.noarch.rpm`.

Without a package, astop is a single file: copy `astop/astop.py` anywhere and run it with
`python3`.

## Licence

GPL-2.0-only (see [LICENSE](LICENSE)). Every source file carries an
`SPDX-License-Identifier: GPL-2.0-only` header.

## Contributions, AI-assisted ones included

Contributions are welcome: bug reports, results from other machines, and pull requests. Work
done with AI coding assistants or agents is welcome too; most of this repository was written
that way. Please review and test what you submit, say in the pull request what you tested it on,
and mention the AI tool if you used one.

Asahi Linux does not accept generative-AI material in contributions, because of its clean-room
reverse-engineering requirements ([policy](https://asahilinux.org/llm-policy/)). If you
contribute to Asahi, read that policy before you read the code here.

Each utility keeps a decision log in its `docs/decisions/` directory: one file per decision,
including the measurements behind it. Changes that alter a decision add a new record.
