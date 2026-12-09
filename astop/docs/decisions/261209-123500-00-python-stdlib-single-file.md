# The dashboard is one stdlib-only Python file

Date: 2026-12-09.

## Decision

`astop.py` is a single Python 3 file that uses only the standard library
(`curses` for the screen). It runs as `python3 astop.py` and imports as the
module `astop`.

## Why

- Fedora Asahi Remix already has Python 3 with `curses`, so deployment is
  copying one file. A static binary needs a build pipeline (a toolchain
  container), release artefacts and a way to keep the binary and its source in
  step.
- Overhead is inside the budget (< 1 % of one core at a 1 s refresh), measured
  on an M1 Max Mac Studio, an M1 Pro and an M1 Max laptop. See the README,
  "Overhead".
- The file can be read and patched on the machine it runs on.

## Costs accepted

- About 20 MiB RSS, where a Go binary would use roughly 5 to 8 MiB.
- CPython start-up costs about 50 ms of CPU per run, so `--once` in a tight loop
  is wasteful; an exporter should keep one process running.

## Revisit when

- a metrics exporter wants a long-running server: it may import `astop` or be
  written in Go against the `--json` schema.
- overhead measurements on a busier machine exceed the budget.
