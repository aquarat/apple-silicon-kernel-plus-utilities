# SPDX-License-Identifier: GPL-2.0-only
# COPR "make_srpm" entry point. COPR runs, as root, in a Fedora mock chroot:
#   make -f <clone>/.copr/Makefile srpm outdir=<dir> spec=<path from the package definition>
# The package is the directory of `spec`: <utility>/<utility>.spec.
# PKG=<utility> overrides. Locally: make -f .copr/Makefile srpm outdir=out PKG=astop

TOP := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
outdir ?= $(TOP)/out
spec ?=
PKG ?= $(notdir $(patsubst %/,%,$(dir $(spec))))

DEPS := rpm-build git-core tar gzip

.PHONY: srpm deps
srpm: deps
	@test -n "$(PKG)" || { echo "set spec=<utility>/<utility>.spec or PKG=<utility>"; exit 1; }
	mkdir -p $(outdir)
	bash $(TOP)/scripts/make-srpm.sh $(PKG) $(outdir)

# In COPR (root, dnf present) install what make-srpm.sh needs; elsewhere
# assume it is there.
deps:
	@if [ "$$(id -u)" = 0 ] && command -v dnf >/dev/null; then \
	    dnf -y -q install --setopt=install_weak_deps=False $(DEPS); \
	fi
