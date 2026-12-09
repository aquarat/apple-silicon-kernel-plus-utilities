# SPDX-License-Identifier: GPL-2.0-only
Name:           astop
Version:        0.3.0
Release:        1%{?dist}
Summary:        Terminal dashboard for Apple silicon Macs running Linux

License:        GPL-2.0-only
URL:            https://github.com/aquarat/apple-silicon-kernel-plus-utilities
Source0:        astop-%{version}.tar.gz

BuildArch:      noarch
BuildRequires:  python3
Requires:       python3

%description
astop (apple-silicon-top) is a mactop-like terminal dashboard for Apple
silicon Macs running Linux: CPU clusters and frequencies, Neural Engine and
GPU use (device-wide and per process from DRM fdinfo), SMC power sensors,
temperatures and fans, battery, memory and pressure, network and disk, history
sparklines and a sortable top-processes table, in bordered panels. It is one
Python 3 file using only the standard library and needs no root for the
default view. --once and --json print snapshots for scripts and exporters.

%prep
%autosetup -n astop-%{version}

%build
# Nothing to build: one Python file.

%install
install -D -m 0755 astop.py %{buildroot}%{_bindir}/astop
sed -i '1s|^#!/usr/bin/env python3$|#!/usr/bin/python3|' %{buildroot}%{_bindir}/astop

%check
# The tests use recorded sysfs/procfs fixtures, so they run anywhere.
python3 -m unittest discover -s tests -v

%files
%license LICENSE
%doc README.md docs/decisions
%{_bindir}/astop

%changelog
* Wed Dec 09 2026 aquarat <3090997+aquarat@users.noreply.github.com> - 0.3.0-1
- First package: panel layout, process table, scrubbed fixture recording.
