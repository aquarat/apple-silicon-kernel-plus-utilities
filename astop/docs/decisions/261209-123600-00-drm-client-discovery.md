Superseded in part by `261209-140000-00-process-table.md` (intervals).

# DRM client discovery: incremental /proc scan

Date: 2026-12-09.

## Decision

Per-process GPU and ANE usage comes only from the standard DRM fdinfo keys
(`drm-driver`, `drm-client-id`, `drm-engine-<name>`, `drm-engine-capacity-<name>`,
memory keys). The fds are found by reading `/proc/<pid>/fd` links:

- `/proc` is listed at most every 2 s, and only when the fork counter
  (`processes` in `/proc/stat`) moved.
- A new PID is scanned on the refresh after it appears, so processes that live
  for under a second are never scanned; for its first 30 s it is rechecked every
  refresh if its set of fd numbers changed (workers that load a model and open
  the device later).
- Every `--scan-interval` seconds (default 10) known readable PIDs are rescanned
  if their set of fd numbers changed.
- Every 30th rescan (about every 5 minutes) every PID is rescanned, which also
  catches an fd number that was closed and reopened on a DRM device and other
  users' processes that were unreadable before.
- fds whose fdinfo has no `drm-*` keys are re-read only at rescans.
- Clients are deduplicated by `(drm-driver, drm-client-id)`; fds without a
  client id count per (pid, fd).

## Why

A full walk of every fd of every process each second cost up to 0.4 % of one
core on a busy Mac Studio (about 1000 processes, about 1000 fds in the user's
own processes). At a real 1 s cadence even listing `/proc` costs about 2.4 ms on
that machine. With this scheme the whole tool stays between 0.5 and 0.7 % of one
core on all three test machines. The reader does not
know any driver: it lights up for the `ane` and `asahi` drivers as
soon as they print the keys.

## Costs accepted

A new client shows up 1 to 3 s after its process starts. A long-running
process that reuses an fd number for a newly opened DRM device shows up after
up to 5 minutes.
