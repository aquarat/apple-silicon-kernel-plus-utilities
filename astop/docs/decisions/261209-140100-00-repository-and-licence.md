# astop lives in apple-silicon-kernel-plus-utilities, under GPL-2.0-only

Date: 2026-12-09. Maintainer's decision.

## Decision

astop moves to the `apple-silicon-kernel-plus-utilities` repository as its first utility, in
its own directory. The repository is for user-space tools that go with the
apple-silicon-kernel-plus kernel and drivers. Licence: GPL-2.0-only, with SPDX headers in
every source file. The history starts fresh in this repository.

## Why

The tools read interfaces that kernel-plus adds (the ANE driver's counters and fdinfo, the
GPU driver's fdinfo), so they belong next to it and under the kernel's licence.
