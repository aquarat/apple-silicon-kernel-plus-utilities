#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build the SRPM of one utility from this checkout.
#
#   scripts/make-srpm.sh astop OUTDIR
#
# COPR runs this through .copr/Makefile (the make_srpm method). The source
# tarball is the utility's directory plus the top-level LICENSE, named
# <name>-<version>/ with the version taken from the spec.
set -euo pipefail
name=${1:?utility name}
outdir=$(realpath "${2:?output directory}")
top=$(cd "$(dirname "$0")/.." && pwd)
spec="$top/$name/$name.spec"
version=$(rpmspec -q --srpm --qf '%{version}' "$spec")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/$name-$version" "$work/SOURCES"
# Tracked files only, as committed (fixtures keep their symlinks).
git -C "$top" archive HEAD "$name" | tar -x -C "$work"
cp -a "$work/$name/." "$work/$name-$version/"
cp "$top/LICENSE" "$work/$name-$version/LICENSE"
tar -C "$work" -czf "$work/SOURCES/$name-$version.tar.gz" "$name-$version"
rpmbuild -bs "$spec" \
    --define "_sourcedir $work/SOURCES" \
    --define "_srcrpmdir $outdir"
