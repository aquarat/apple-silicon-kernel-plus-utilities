#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""apple-silicon-top (astop): a terminal dashboard for Apple Silicon Linux hosts.

Shows CPU clusters and cores, the Neural Engine (ANE), the GPU, SMC power
sensors, temperatures, fans, battery, memory, pressure stall information,
network and disk throughput, short history sparklines, and a sortable table
of the top processes with their CPU, memory, GPU and ANE use.

Standard library only. The collection code (Source, Collector, derive) has no
curses dependency, so an exporter can import this file and call
Collector.collect(), or run `astop.py --json` and read one JSON object per line.

Data sources and what needs root are listed in README.md.
"""

import argparse
import curses
import heapq
import json
import locale
import os
import pwd
import resource
import shutil
import signal
import sys
import time

VERSION = "0.3.0"
SCHEMA = 1

DRM_DEV_PREFIXES = ("/dev/dri/", "/dev/accel/")


# --------------------------------------------------------------------------
# File access. Every read goes through a Source so tests can point the
# collector at a recorded tree (fixtures) and --record can copy what was read.
# --------------------------------------------------------------------------

class Source:
    """Read files below `root` ('' or '/' means the live system)."""

    def __init__(self, root="/"):
        root = root.rstrip("/")
        self.root = os.path.realpath(root) if root else ""

    def path(self, p):
        return self.root + p if self.root else p

    def read(self, p):
        try:
            fd = os.open(self.path(p), os.O_RDONLY)
        except OSError:
            return None
        try:
            # sysfs and most proc files return everything in one read.
            b = os.read(fd, 65536)
            if len(b) == 65536:
                chunks = [b]
                while b:
                    b = os.read(fd, 65536)
                    chunks.append(b)
                b = b"".join(chunks)
            return b.decode("utf-8", "replace")
        except OSError:
            return None
        finally:
            os.close(fd)

    def read_int(self, p):
        s = self.read(p)
        if s is None:
            return None
        try:
            return int(s.strip().split()[0])
        except (ValueError, IndexError):
            return None

    def read_str(self, p):
        s = self.read(p)
        return None if s is None else s.strip().strip("\0")

    def listdir(self, p):
        try:
            return os.listdir(self.path(p))
        except OSError:
            return []

    def scandir_names(self, p):
        """Names in a directory; raises PermissionError so callers can count it."""
        with os.scandir(self.path(p)) as it:
            return [e.name for e in it]

    def readlink(self, p):
        try:
            return os.readlink(self.path(p))
        except OSError:
            return None

    def exists(self, p):
        return os.path.exists(self.path(p))

    def isdir(self, p):
        return os.path.isdir(self.path(p))

    def realpath(self, p):
        rp = os.path.realpath(self.path(p))
        if self.root and rp.startswith(self.root + "/"):
            rp = rp[len(self.root):]
        return rp

    def stat_uid(self, p):
        try:
            return os.stat(self.path(p)).st_uid
        except OSError:
            return None


class Scrubber:
    """Removes identifying data from the files --record writes.

    The collector gets the real contents; only the copies are changed:
    - process names (/proc/<pid>/comm) become stand-ins, process-one,
      process-two, ..., the same stand-in for a PID in both samples;
    - the boot time (btime in /proc/stat) becomes 0;
    - uevent files keep only DRIVER, OF_NAME and OF_FULLNAME (no MODALIAS,
      serial numbers, PRODUCT ids or device names);
    - swap files are renamed /swapfile-1, ...; zram devices keep their names;
    - /proc/net/dev and /proc/diskstats keep only the physical interfaces and
      whole disks astop reads (no VPN, container or bridge names);
    - drm-client-name lines (set by applications) are dropped from fdinfo.
    User names are never recorded. Nothing else read by the collector is
    identifying: numbers, sensor labels, device-tree model and compatible
    strings, kernel release.
    """

    WORDS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
             "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
             "seventeen", "eighteen", "nineteen", "twenty")

    def __init__(self):
        self.names = {}
        self.swaps = {}
        self.net = set()
        self.disks = set()

    def stand_in(self, pid):
        if pid not in self.names:
            n = len(self.names)
            self.names[pid] = "process-" + (self.WORDS[n] if n < len(self.WORDS) else str(n + 1))
        return self.names[pid]

    def text(self, p, s):
        parts = p.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "proc" and parts[1].isdigit() and parts[2] == "comm":
            return self.stand_in(int(parts[1])) + "\n"
        if p == "/proc/stat":
            return "".join("btime 0\n" if ln.startswith("btime ") else ln + "\n"
                           for ln in s.splitlines())
        if p.endswith("/uevent"):
            if p.startswith("/sys/class/net/") and p.endswith("/device/uevent"):
                self.net.add(parts[3])
            if p.startswith("/sys/block/") and p.endswith("/device/uevent"):
                self.disks.add(parts[2])
            return "".join(ln + "\n" for ln in s.splitlines()
                           if ln.startswith(("DRIVER=", "OF_NAME=", "OF_FULLNAME=")))
        if p == "/proc/swaps":
            out = []
            for i, ln in enumerate(s.splitlines()):
                f = ln.split()
                if i and f and not f[0].startswith("/dev/zram"):
                    name = self.swaps.setdefault(f[0], f"/swapfile-{len(self.swaps) + 1}")
                    ln = ln.replace(f[0], name.ljust(len(f[0])), 1)
                out.append(ln + "\n")
            return "".join(out)
        if p == "/proc/net/dev":
            lines = s.splitlines()
            return "".join(ln + "\n" for i, ln in enumerate(lines)
                           if i < 2 or ln.partition(":")[0].strip() in self.net)
        if p == "/proc/diskstats":
            return "".join(ln + "\n" for ln in s.splitlines()
                           if len(ln.split()) > 2 and ln.split()[2] in self.disks)
        if "/fdinfo/" in p:
            return "".join(ln + "\n" for ln in s.splitlines()
                           if not ln.startswith("drm-client-name:"))
        return s


class RecordingSource(Source):
    """A live Source that copies every file it reads into `out`, scrubbed.

    Only numeric sysfs/proc data is read by the collector. Symlinks under
    /proc/<pid>/fd are copied only when they point at a DRM device, so no
    other file names of any process end up in a fixture. The copies go
    through a Scrubber (process names, boot time, device identifiers).
    """

    def __init__(self, out, root="/", scrubber=None):
        super().__init__(root)
        self.out = out
        self.scrubber = scrubber or Scrubber()

    def _dest(self, p):
        return os.path.join(self.out, p.lstrip("/"))

    def _mirror_dirs(self, p):
        """Create p's parent directories in the fixture, reproducing the
        relative symlinks along the way (/sys/class/* -> /sys/devices/...),
        so realpath() gives the same answer in the fixture as on the host.
        Absolute links (/proc/device-tree) become plain directories."""
        live = self.path("")
        cur = ""
        for part in p.strip("/").split("/")[:-1]:
            cur += "/" + part
            lp = live + cur
            d = self._dest(cur)
            if os.path.islink(lp) and not os.path.lexists(d):
                tgt = os.readlink(lp)
                if not tgt.startswith("/"):
                    os.symlink(tgt, d)
                    os.makedirs(os.path.realpath(d), exist_ok=True)
                    continue
            if not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
        return self._dest(p)

    def read(self, p):
        s = super().read(p)
        if s is not None:
            with open(self._mirror_dirs(p), "w") as f:
                f.write(self.scrubber.text(p, s))
        return s

    def readlink(self, p):
        t = super().readlink(p)
        if t is not None and t.startswith(DRM_DEV_PREFIXES):
            d = self._mirror_dirs(p)
            if os.path.lexists(d):
                os.unlink(d)
            os.symlink(t, d)
        return t


# --------------------------------------------------------------------------
# Parsers (pure functions, unit-tested directly)
# --------------------------------------------------------------------------

def parse_cpu_list(s):
    """'0-3 6 8-9' or '0-3,6' -> [0, 1, 2, 3, 6, ...]"""
    out = []
    for part in s.replace(",", " ").split():
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def parse_proc_stat(text):
    """Per-CPU (busy, total) jiffies from /proc/stat. Key 'all' is the sum line."""
    out = {}
    for line in text.splitlines():
        if not line.startswith("cpu"):
            break
        f = line.split()
        name = f[0][3:]
        v = [int(x) for x in f[1:]]
        # user nice system idle iowait irq softirq steal guest guest_nice;
        # guest time is already included in user/nice.
        total = sum(v[:8])
        idle = v[3] + (v[4] if len(v) > 4 else 0)
        out["all" if name == "" else int(name)] = (total - idle, total)
    return out


def parse_kv_lines(text):
    """'key value' or 'key: value' lines -> {key: int-or-str}."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if ":" in line.split()[0]:
            k, _, v = line.partition(":")
        else:
            k, _, v = line.partition(" ")
        k, v = k.strip(), v.strip()
        try:
            out[k] = int(v.split()[0]) if v else v
        except ValueError:
            out[k] = v
    return out


def parse_meminfo(text):
    """/proc/meminfo -> {key: bytes}."""
    out = {}
    for line in text.splitlines():
        k, _, v = line.partition(":")
        f = v.split()
        if not f:
            continue
        try:
            n = int(f[0])
        except ValueError:
            continue
        out[k] = n * 1024 if len(f) > 1 and f[1] == "kB" else n
    return out


def parse_psi(text):
    """/proc/pressure/<res> -> {'some': {'avg10':..,'avg60':..,'avg300':..,'total':..}, 'full': ...}"""
    out = {}
    for line in text.splitlines():
        f = line.split()
        if not f:
            continue
        d = {}
        for kv in f[1:]:
            k, _, v = kv.partition("=")
            try:
                d[k] = int(v) if k == "total" else float(v)
            except ValueError:
                pass
        out[f[0]] = d
    return out


def parse_time_in_state(text):
    """cpufreq stats/time_in_state -> {khz: 10ms-units}"""
    out = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) == 2:
            try:
                out[int(f[0])] = int(f[1])
            except ValueError:
                pass
    return out


def parse_swaps(text):
    out = []
    for line in text.splitlines()[1:]:
        f = line.split()
        if len(f) >= 4:
            try:
                out.append({"name": f[0], "type": f[1],
                            "size": int(f[2]) * 1024, "used": int(f[3]) * 1024})
            except ValueError:
                pass
    return out


def parse_net_dev(text):
    """/proc/net/dev -> {iface: (rx_bytes, tx_bytes)}"""
    out = {}
    for line in text.splitlines()[2:]:
        name, _, rest = line.partition(":")
        f = rest.split()
        if len(f) >= 9:
            try:
                out[name.strip()] = (int(f[0]), int(f[8]))
            except ValueError:
                pass
    return out


def parse_diskstats(text, names):
    """/proc/diskstats -> {disk: (read_bytes, written_bytes)} for the given disks."""
    out = {}
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 10 and f[2] in names:
            try:
                out[f[2]] = (int(f[5]) * 512, int(f[9]) * 512)
            except ValueError:
                pass
    return out


PF_KTHREAD = 0x00200000


def parse_pid_stat(text):
    """/proc/<pid>/stat -> (comm, state, ticks, threads, rss_pages, kthread) or None."""
    i = text.rfind(")")
    if i < 0:
        return None
    f = text[i + 2:].split()
    if len(f) < 22:
        return None
    try:
        return (text[text.find("(") + 1:i], f[0], int(f[11]) + int(f[12]), int(f[17]),
                int(f[21]), bool(int(f[6]) & PF_KTHREAD))
    except ValueError:
        return None


MEM_UNITS = {"": 1, "B": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3, "kB": 1024}


def parse_fdinfo(text):
    """DRM fdinfo (Documentation/gpu/drm-usage-stats.rst) -> dict or None.

    Returns None when the file has no drm-* keys at all. Engine busy time
    is in ns; memory values are converted to bytes.
    """
    if text is None or "drm-" not in text:
        return None
    c = {"driver": None, "client_id": None, "pdev": None, "name": None,
         "engines": {}, "capacity": {}, "cycles": {}, "maxfreq": {},
         "memory": {}}
    for line in text.splitlines():
        if not line.startswith("drm-"):
            continue
        k, _, v = line.partition(":")
        v = v.strip()
        try:
            if k == "drm-driver":
                c["driver"] = v
            elif k == "drm-client-id":
                c["client_id"] = int(v)
            elif k == "drm-pdev":
                c["pdev"] = v
            elif k == "drm-client-name":
                c["name"] = v
            elif k.startswith("drm-engine-capacity-"):
                c["capacity"][k[len("drm-engine-capacity-"):]] = int(v.split()[0])
            elif k.startswith("drm-engine-"):
                c["engines"][k[len("drm-engine-"):]] = int(v.split()[0])
            elif k.startswith("drm-cycles-"):
                c["cycles"][k[len("drm-cycles-"):]] = int(v.split()[0])
            elif k.startswith("drm-maxfreq-"):
                c["maxfreq"][k[len("drm-maxfreq-"):]] = int(v.split()[0])
            elif k.startswith(("drm-total-", "drm-shared-", "drm-resident-",
                               "drm-active-", "drm-purgeable-", "drm-memory-")):
                f = v.split()
                c["memory"][k[4:]] = int(f[0]) * MEM_UNITS.get(f[1] if len(f) > 1 else "", 1)
        except (ValueError, IndexError):
            continue
    return c


# --------------------------------------------------------------------------
# DRM client discovery
# --------------------------------------------------------------------------

class DrmScanner:
    """Finds open DRM/accel device fds in /proc/<pid>/fd.

    Walking every fd of every process each second is the most expensive
    thing this tool could do, so:
    - /proc is listed at most every `list_interval` seconds, and only when
      the fork counter moved; a new PID is scanned on the next tick if it
      still exists (a new GPU or ANE client is usually a new process, and
      most processes on a busy host live for less than a second), then
      again every tick for `young_window` seconds whenever its set of fd
      numbers changes;
    - every `rescan_interval` seconds, readable PIDs whose set of fd numbers
      changed are scanned again;
    - every `deep_every`-th rescan (5 minutes by default), every PID is
      scanned again, including
      fd numbers that were closed and reopened and other users' processes
      that were unreadable before.
    Other users' fd directories are unreadable without root (they need
    PTRACE_MODE_READ); they are counted, not shown.
    """

    def __init__(self, src, rescan_interval=20.0, deep_every=15, young_window=10.0,
                 list_interval=2.0):
        self.src = src
        self.rescan_interval = rescan_interval
        self.list_interval = list_interval
        self._listed = None
        self._forks = None
        self.deep_every = deep_every
        self.young_window = young_window
        self._young = {}        # pid -> time first seen (not at start-up)
        self.pids = {}          # pid -> {"fds": frozenset|None, "drm": {fd: target}}
        self.drm_pids = set()   # pids with at least one DRM fd
        self._names = set()     # last listing of /proc
        self._last = None
        self._rescans = 0
        self.rescanned = False  # whether the last update() was a rescan
        self._me_s = str(os.getpid()) if not src.root else None
        self._pending = []      # PIDs first listed on the previous tick

    def update(self, mono, force=False, forks=None):
        """forks: the 'processes' counter of /proc/stat, if the caller has it."""
        first = self._last is None
        rescan = force or first or (mono - self._last) >= self.rescan_interval
        self.rescanned = rescan
        # Listing /proc is the most expensive step on a busy host (a few ms
        # at low clocks), so it is skipped while no process has been created
        # and otherwise done at most every list_interval seconds.
        due = self._listed is None or mono - self._listed >= self.list_interval
        changed = forks is None or forks != self._forks
        new = ()
        if rescan or (due and changed):
            names = set(self.src.listdir("/proc"))
            new = names - self._names
            for n in self._names - names:
                if n.isdigit():
                    pid = int(n)
                    self.pids.pop(pid, None)
                    self.drm_pids.discard(pid)
            self._names = names
            self._listed = mono
            self._forks = forks
        names = self._names
        if rescan:
            self._last = mono
            self._rescans += 1
            deep = force or self._rescans % self.deep_every == 0
            for pid, info in list(self.pids.items()):
                if deep or info["fds"] is not None:
                    self._scan(pid, None if deep else info)
        else:
            # Young processes (workers that load a model first and open the
            # device later) are checked every tick for a while; unchanged fd
            # sets cost one directory read.
            for pid, born in list(self._young.items()):
                info = self.pids.get(pid)
                if info is None or mono - born > self.young_window:
                    del self._young[pid]
                elif info["fds"] is not None:
                    self._scan(pid, info)
        # New PIDs are scanned on the tick after they appear, so the many
        # processes that live for less than a refresh (compilers, shells)
        # are never scanned. At start-up and on forced scans, at once.
        pending = [n for n in self._pending if n in names]
        self._pending = []
        for n in new:
            if n.isdigit() and n != self._me_s:
                if first or force:
                    pending.append(n)
                else:
                    self._pending.append(n)
        for n in pending:
            pid = int(n)
            self._scan(pid, None)
            if not first:
                self._young[pid] = mono

    def _scan(self, pid, prev):
        s = self.src
        try:
            names = s.scandir_names(f"/proc/{pid}/fd")
        except PermissionError:
            self.pids[pid] = {"fds": None, "drm": {}}
            self.drm_pids.discard(pid)
            return
        except OSError:
            # exited (it drops out of the next /proc listing) or a zombie
            self.pids[pid] = {"fds": frozenset(), "drm": {}}
            self.drm_pids.discard(pid)
            return
        sig = frozenset(names)
        if prev is not None and prev["fds"] == sig:
            return
        drm = {}
        for fd in names:
            tgt = s.readlink(f"/proc/{pid}/fd/{fd}")
            if tgt and tgt.startswith(DRM_DEV_PREFIXES):
                drm[int(fd)] = tgt
        self.pids[pid] = {"fds": sig, "drm": drm}
        if drm:
            self.drm_pids.add(pid)
        else:
            self.drm_pids.discard(pid)

    def known(self):
        return [((pid, fd), tgt) for pid in self.drm_pids
                for fd, tgt in self.pids[pid]["drm"].items()]

    def drop(self, pid, fd):
        info = self.pids.get(pid)
        if info:
            info["drm"].pop(fd, None)
            info["fds"] = frozenset()   # force a rescan of this PID next time
            if not info["drm"]:
                self.drm_pids.discard(pid)

    def counts(self):
        unreadable = sum(1 for i in self.pids.values() if i["fds"] is None)
        return {"readable": len(self.pids) - unreadable, "unreadable": unreadable}


# --------------------------------------------------------------------------
# Process table
# --------------------------------------------------------------------------

_USERS = {}


def user_name(uid):
    if uid is None:
        return None
    if uid not in _USERS:
        try:
            _USERS[uid] = pwd.getpwuid(uid).pw_name
        except KeyError:
            _USERS[uid] = str(uid)
    return _USERS[uid]


class ProcTable:
    """CPU % and RSS of every process from /proc/<pid>/stat (readable for all
    users without root).

    Swept every `interval` seconds, not every refresh. Each sweep reads the
    processes that used CPU at their last read and new ones; idle user
    processes are read again every `full_every`-th sweep (20 s by default)
    and idle kernel threads every `kthread_every`-th (90 s; a busy host can
    have hundreds of idle kworkers). A skipped process's CPU % at its next
    read is the average since its previous read, so the figures stay right;
    a process waking up shows within one of those periods.
    The PID list is the DrmScanner's /proc listing, so /proc is listed once.
    CPU % is per core, as in top: a process using two cores shows 200 %.
    """

    def __init__(self, src, interval=5.0, full_every=4, kthread_every=18):
        self.src = src
        self.interval = interval
        self.full_every = full_every
        self.kthread_every = kthread_every
        self.full = False
        self._idle = set()      # pids whose CPU time did not move at their last read
        self.hz = os.sysconf("SC_CLK_TCK")
        self.page = os.sysconf("SC_PAGE_SIZE")
        self.rows = {}          # pid -> row dict
        self._prev = {}         # pid -> (ticks, t_ns)
        self._kthreads = set()
        self._uids = {}
        self._last = None
        self._sweeps = 0
        self.swept = False
        self._names = None      # the listing last seen (the scanner's set)
        self._known = set()     # pids in it

    def update(self, mono, t_ns, names, force=False):
        self.swept = False
        if not force and self._last is not None and mono - self._last < self.interval:
            return
        self._last = mono
        self._sweeps += 1
        self.swept = True
        full = force or self._sweeps % self.full_every == 1
        kfull = force or self._sweeps % self.kthread_every == 1
        self.full = full
        s = self.src
        root = s.path("/proc/")
        rows, prevs, kthreads, page = self.rows, self._prev, self._kthreads, self.page
        idle = self._idle
        if names is not self._names:
            # A new /proc listing: drop the PIDs that are gone. Set
            # operations keep the per-sweep Python work proportional to
            # the processes read, not to all PIDs (a busy host can have a
            # thousand idle kworkers).
            self._names = names
            self._known = {int(n) for n in names if n.isdigit()}
            for pid in [p for p in rows if p not in self._known]:
                self._drop(pid)
        if kfull:
            targets = list(self._known)
        elif full:
            targets = self._known - (idle & kthreads)
        else:
            targets = self._known - idle
        # Hot loop: one open/read/close per process and as little Python as
        # possible. Reading /proc/<pid>/stat costs the kernel ~25 us per
        # process (it sums the times of every thread).
        for pid in targets:
            n = str(pid)
            try:
                fd = os.open(root + n + "/stat", os.O_RDONLY)
            except OSError:
                self._drop(pid)         # exited since the listing
                continue
            try:
                b = os.read(fd, 4096)
            except OSError:
                b = b""
            finally:
                os.close(fd)
            i = b.rfind(b")")
            f = b[i + 2:].split(None, 22)
            if i < 0 or len(f) < 22:
                self._drop(pid)
                continue
            ticks = int(f[11]) + int(f[12])
            prev = prevs.get(pid)
            row = rows.get(pid)
            prevs[pid] = (ticks, t_ns)
            if prev is not None and prev[0] == ticks:
                idle.add(pid)
            else:
                idle.discard(pid)
            if row is not None and prev is not None and prev[0] == ticks and not full:
                row["cpu"] = 0.0
                row["rss"] = int(f[21]) * page
                row["state"] = f[0].decode()
                continue
            cpu = None
            if prev and t_ns > prev[1] and ticks >= prev[0]:
                cpu = 100.0 * (ticks - prev[0]) / self.hz / ((t_ns - prev[1]) / 1e9)
            if row is None:
                kthread = bool(int(f[6]) & PF_KTHREAD)
                if kthread:
                    kthreads.add(pid)
                if pid not in self._uids:
                    self._uids[pid] = s.stat_uid("/proc/" + n)
                row = rows[pid] = {"pid": pid, "user": user_name(self._uids[pid]),
                                   "kthread": kthread}
            row["comm"] = b[b.find(b"(") + 1:i].decode("utf-8", "replace")
            row["state"] = f[0].decode()
            row["cpu"] = cpu
            row["rss"] = int(f[21]) * page
            row["threads"] = int(f[17])

    def _drop(self, pid):
        self.rows.pop(pid, None)
        self._prev.pop(pid, None)
        self._uids.pop(pid, None)
        self._kthreads.discard(pid)
        self._idle.discard(pid)
        self._known.discard(pid)


# --------------------------------------------------------------------------
# Collector
# --------------------------------------------------------------------------

class Collector:
    """Samples counters; derive() turns two samples into rates.

    collect() keeps the previous sample and returns the derived snapshot
    (a JSON-serialisable dict, schema SCHEMA), which is what the UI draws
    and what --json prints.
    """

    def __init__(self, source=None, scan_interval=20.0, rediscover_interval=60.0,
                 slow_interval=5.0, proc_interval=5.0, procs=True):
        self.src = source or Source()
        self.scanner = DrmScanner(self.src, rescan_interval=scan_interval, list_interval=5.0)
        self._procs_snap = None
        self._procs_key = None
        self._swap_cache = None
        self._psi_t = None
        self._psi_cache = {}
        self.procs = ProcTable(self.src, interval=proc_interval) if procs else None
        self.proc_sort = "cpu"
        self.proc_limit = 20
        self.rediscover_interval = rediscover_interval
        self.slow_interval = slow_interval
        self._slow_t = None
        self._hw_cache = {}
        self._ps_cache = []
        self.static = None
        self._static_t = None
        self._users = {}
        self.prev = None

    # ---- static topology ------------------------------------------------

    def discover(self):
        s = self.src
        st = {}
        st["model"] = s.read_str("/proc/device-tree/model") or s.read_str(
            "/sys/devices/virtual/dmi/id/product_name")
        st["kernel"] = s.read_str("/proc/sys/kernel/osrelease")
        st["clusters"] = self._discover_clusters()
        st["hwmon"] = self._discover_hwmon()
        st["power_supplies"] = self._discover_power_supplies()
        st["drm_devices"] = self._discover_drm_devices()
        st["ane"] = self._discover_ane(st["drm_devices"])
        st["zram"] = sorted(n for n in s.listdir("/sys/block") if n.startswith("zram"))
        # Physical network interfaces and whole disks: those backed by a
        # device (no lo, bridges, veth, tun; no zram, loop, dm or partitions).
        st["net"] = sorted(n for n in s.listdir("/sys/class/net")
                           if s.read(f"/sys/class/net/{n}/device/uevent") is not None)
        st["disks"] = sorted(n for n in s.listdir("/sys/block")
                             if s.read(f"/sys/block/{n}/device/uevent") is not None)
        self.static = st
        return st

    def _discover_clusters(self):
        s = self.src
        base = "/sys/devices/system/cpu"
        online = s.read_str(base + "/online")
        cpus = parse_cpu_list(online) if online else []
        caps = {}
        for c in cpus:
            caps[c] = s.read_int(f"{base}/cpu{c}/cpu_capacity")
        policies = []
        for name in sorted(s.listdir(base + "/cpufreq"), key=lambda n: (len(n), n)):
            if not name.startswith("policy"):
                continue
            p = f"{base}/cpufreq/{name}"
            rel = s.read_str(p + "/related_cpus")
            if not rel:
                continue
            policies.append({
                "policy": name,
                "cpus": parse_cpu_list(rel),
                "min_khz": s.read_int(p + "/cpuinfo_min_freq"),
                "max_khz": s.read_int(p + "/cpuinfo_max_freq"),
            })
        if not policies:
            # No cpufreq: group by topology cluster_id, or one group.
            groups = {}
            for c in cpus:
                cid = s.read_int(f"{base}/cpu{c}/topology/cluster_id")
                groups.setdefault(cid if cid is not None else 0, []).append(c)
            policies = [{"policy": None, "cpus": v, "min_khz": None, "max_khz": None}
                        for _, v in sorted(groups.items())]
        maxcap = max([v for v in caps.values() if v] or [0])
        ne = np_ = 0
        for pol in policies:
            pc = [caps.get(c) for c in pol["cpus"] if caps.get(c)]
            if maxcap and pc and max(pc) < maxcap:
                pol["type"] = "E"
                pol["name"] = f"E{ne}"
                ne += 1
            elif maxcap and pc:
                pol["type"] = "P"
                pol["name"] = f"P{np_}"
                np_ += 1
            else:
                pol["type"] = "C"
                pol["name"] = f"C{ne + np_}"
                ne += 1
        # A single E or P cluster drops its index ("E" rather than "E0").
        for t, n in (("E", ne), ("P", np_)):
            if n == 1:
                for pol in policies:
                    if pol["type"] == t:
                        pol["name"] = t
        return policies

    def _discover_hwmon(self):
        s = self.src
        sensors = []
        base = "/sys/class/hwmon"
        for h in sorted(s.listdir(base), key=lambda n: (len(n), n)):
            hp = f"{base}/{h}"
            chip = s.read_str(hp + "/name") or h
            files = s.listdir(hp)
            for f in sorted(files):
                if not f.endswith("_input"):
                    continue
                stem = f[:-6]
                kind = stem.rstrip("0123456789")
                if kind not in ("power", "temp", "fan", "in", "curr"):
                    continue
                label = s.read_str(f"{hp}/{stem}_label") if (stem + "_label") in files else None
                # Unlabelled sensors outside the SMC (speaker amplifiers and
                # the like) are skipped: they say nothing useful and each
                # read can be a bus transaction.
                if label is None and not chip.startswith("macsmc"):
                    continue
                sensors.append({"chip": chip, "hwmon": h, "sensor": stem, "kind": kind,
                                "label": label, "path": f"{hp}/{f}"})
        return sensors

    def _discover_power_supplies(self):
        s = self.src
        out = []
        base = "/sys/class/power_supply"
        for n in sorted(s.listdir(base)):
            t = s.read_str(f"{base}/{n}/type")
            if t in ("Battery", "Mains"):
                out.append({"name": n, "type": t})
        return out

    def _discover_drm_devices(self):
        """Device node name -> driver name, for /sys/class/drm and /sys/class/accel."""
        s = self.src
        out = {}
        for cls in ("drm", "accel"):
            for n in s.listdir(f"/sys/class/{cls}"):
                if not (n.startswith("card") or n.startswith("renderD") or n.startswith("accel")):
                    continue
                if "-" in n:
                    continue   # connectors such as card2-HDMI-A-1
                ue = s.read(f"/sys/class/{cls}/{n}/device/uevent") or ""
                drv = None
                for line in ue.splitlines():
                    if line.startswith("DRIVER="):
                        drv = line[7:]
                out[n] = {"class": cls, "driver": drv}
        return out

    def _discover_ane(self, drm_devices):
        """Find ANE devices: DT nodes, sysfs counters, bound driver."""
        s = self.src
        # Device tree nodes, to tell "no ANE" from "driver not loaded".
        dt_nodes = []
        for n in sorted(s.listdir("/proc/device-tree/soc")):
            base = n.split("@")[0]
            if base not in ("ane", "npu") and not base.startswith("ane"):
                continue
            compat = s.read(f"/proc/device-tree/soc/{n}/compatible") or ""
            if "-ane" not in compat and "ane" != base:
                continue
            status = s.read_str(f"/proc/device-tree/soc/{n}/status")
            name, _, addr = n.partition("@")
            dt_nodes.append({"node": n, "compatible": compat.split("\0")[0],
                             "status": status, "sysfs": f"{addr}.{name}" if addr else n})
        # ane_stats of accel devices and of the platform devices of DT nodes.
        stats = []
        seen = set()
        cands = []
        for n, d in sorted(drm_devices.items()):
            if d["class"] == "accel":
                cands.append(f"/sys/class/accel/{n}/device/ane_stats")
        for d in dt_nodes:
            cands.append(f"/sys/bus/platform/devices/{d['sysfs']}/ane_stats")
        for c in cands:
            if s.read(c) is None:
                continue
            rp = s.realpath(c)
            if rp in seen:
                continue
            seen.add(rp)
            dev = os.path.dirname(rp)
            name = os.path.basename(dev)
            for line in (s.read(dev + "/uevent") or "").splitlines():
                if line.startswith("OF_FULLNAME="):
                    name = line.rsplit("/", 1)[-1]
            stats.append({"name": name, "stats": rp, "dir": dev})
        if stats:
            state = "active"
        elif not dt_nodes:
            state = "absent"
        elif all(d["status"] in ("disabled", "fail") for d in dt_nodes):
            state = "disabled"
        else:
            state = "driver-not-loaded"
            for d in dt_nodes:
                if s.exists(f"/sys/bus/platform/devices/{d['sysfs']}/driver"):
                    state = "no-stats"   # bound, but no ane_stats (stats=0 or old driver)
        return {"state": state, "devices": stats, "dt_nodes": dt_nodes}

    # ---- sampling -------------------------------------------------------

    def sample(self, now_ns=None, full_scan=None):
        """Read all counters once. Cheap: a few dozen small files."""
        s = self.src
        mono = time.monotonic()
        if self.static is None or (self._static_t is not None and
                                   mono - self._static_t >= self.rediscover_interval):
            self.discover()
            self._static_t = mono
        st = self.static
        t = now_ns if now_ns is not None else time.monotonic_ns()
        r = {"t_ns": t, "wall": time.time()}

        stat = s.read("/proc/stat")
        r["cpu"] = parse_proc_stat(stat) if stat else {}
        la = s.read_str("/proc/loadavg")
        r["loadavg"] = [float(x) for x in la.split()[:3]] if la else None
        freqs = {}
        for pol in st["clusters"]:
            if not pol["policy"]:
                continue
            p = f"/sys/devices/system/cpu/cpufreq/{pol['policy']}"
            tis = s.read(p + "/stats/time_in_state")
            freqs[pol["policy"]] = {
                "cur_khz": s.read_int(p + "/scaling_cur_freq"),
                "tis": parse_time_in_state(tis) if tis else None,
            }
        r["freq"] = freqs

        # Power sensors every sample; temperatures, fans, voltages, currents
        # and the battery change slowly and each read is an SMC round trip,
        # so they are refreshed every slow_interval seconds.
        slow = bool(full_scan) or self._slow_t is None or \
            mono - self._slow_t >= self.slow_interval
        if slow:
            self._slow_t = mono
        hw = {}
        for sen in st["hwmon"]:
            if slow or sen["kind"] == "power":
                hw[sen["path"]] = s.read_int(sen["path"])
            else:
                hw[sen["path"]] = self._hw_cache.get(sen["path"])
        self._hw_cache = hw
        r["hwmon"] = hw

        ane = []
        for d in st["ane"]["devices"]:
            txt = s.read(d["stats"])
            ane.append({
                "stats": parse_kv_lines(txt) if txt else None,
                "runtime_status": s.read_str(d["dir"] + "/power/runtime_status"),
                "wedged": s.read_int(d["dir"] + "/wedged"),
            })
        r["ane"] = ane

        mi = s.read("/proc/meminfo")
        r["meminfo"] = parse_meminfo(mi) if mi else {}
        if slow or self._swap_cache is None:
            sw = s.read("/proc/swaps")
            zr = {}
            for z in st["zram"]:
                mm = s.read(f"/sys/block/{z}/mm_stat")
                if mm:
                    f = [int(x) for x in mm.split()]
                    zr[z] = {"orig": f[0], "compr": f[1], "used": f[2]}
            self._swap_cache = (parse_swaps(sw) if sw else [], zr)
        r["swaps"], r["zram"] = self._swap_cache
        # The kernel recomputes PSI averages every 2 s; reading faster adds nothing.
        if full_scan or self._psi_t is None or mono - self._psi_t >= 2.0:
            self._psi_t = mono
            psi = {}
            for res in ("cpu", "memory", "io"):
                txt = s.read(f"/proc/pressure/{res}")
                if txt:
                    psi[res] = parse_psi(txt)
            self._psi_cache = psi
        r["psi"] = self._psi_cache

        ps = [] if slow else self._ps_cache
        for p in (st["power_supplies"] if slow else ()):
            base = f"/sys/class/power_supply/{p['name']}"
            if p["type"] == "Battery":
                ps.append({"name": p["name"], "type": "Battery",
                           "capacity": s.read_int(base + "/capacity"),
                           "status": s.read_str(base + "/status"),
                           "power_now": s.read_int(base + "/power_now"),
                           "voltage_now": s.read_int(base + "/voltage_now"),
                           "current_now": s.read_int(base + "/current_now")})
            else:
                ps.append({"name": p["name"], "type": p["type"],
                           "online": s.read_int(base + "/online")})
        self._ps_cache = ps
        r["power_supplies"] = ps

        forks = None
        if stat:
            i = stat.find("\nprocesses ")
            if i >= 0:
                forks = stat[i + 11:stat.find("\n", i + 11)]
        self.scanner.update(mono, force=bool(full_scan), forks=forks)
        r["drm"] = self._read_drm_clients(t)
        r["drm_scan"] = self.scanner.counts()

        nd = s.read("/proc/net/dev")
        r["net"] = {k: v for k, v in parse_net_dev(nd).items() if k in st["net"]} if nd else {}
        ds = s.read("/proc/diskstats") if st["disks"] else None
        r["disk"] = parse_diskstats(ds, st["disks"]) if ds else {}

        if self.procs is not None:
            self.procs.update(mono, t, self.scanner._names, force=bool(full_scan))
            r["procs"] = self.procs.rows
            r["procs_swept"] = self.procs.swept
        else:
            r["procs"] = None
        return r

    def _user(self, pid):
        return user_name(self.src.stat_uid(f"/proc/{pid}"))

    def _read_drm_clients(self, t_ns):
        """Read fdinfo of the known DRM fds; one entry per DRM client.

        Clients are deduplicated by (driver, drm-client-id): dup()ed and
        inherited fds share one client. Fds without drm-client-id are
        keyed per (pid, fd). Fds with no drm-* keys are reported as open
        clients without stats.
        """
        s = self.src
        devs = self.static["drm_devices"]
        clients = {}
        gone = []
        for (pid, fd), tgt in sorted(self.scanner.known()):
            info = self.scanner.pids[pid]
            nostats = info.setdefault("nostats", set())
            # An fd whose fdinfo had no drm-* keys (a driver without usage
            # stats) is re-read only when the scanner rescans.
            if fd in nostats and not self.scanner.rescanned:
                txt = ""
            else:
                txt = s.read(f"/proc/{pid}/fdinfo/{fd}")
                if txt is None:
                    gone.append((pid, fd))
                    continue
            dev = os.path.basename(tgt)
            c = parse_fdinfo(txt)
            ddrv = devs.get(dev, {}).get("driver")
            if c is None:
                nostats.add(fd)
                c = {"driver": ddrv, "client_id": None, "engines": {}, "capacity": {},
                     "cycles": {}, "maxfreq": {}, "memory": {}, "pdev": None,
                     "name": None, "stats": False}
            else:
                nostats.discard(fd)
                c["stats"] = True
                if not c["driver"]:
                    c["driver"] = ddrv
            drv = c["driver"] or "?"
            key = f"{drv}:{c['client_id']}" if c["client_id"] is not None else f"{drv}:fd:{pid}:{fd}"
            if key in clients:
                if pid not in clients[key]["pids"]:
                    clients[key]["pids"].append(pid)
                continue
            if "comm" not in info:
                info["comm"] = s.read_str(f"/proc/{pid}/comm")
                info["user"] = self._user(pid)
            c.update({"key": key, "pid": pid, "pids": [pid], "comm": info["comm"],
                      "user": info["user"], "device": dev, "t_ns": t_ns})
            clients[key] = c
        for pid, fd in gone:
            self.scanner.drop(pid, fd)
        return clients

    # ---- derive ---------------------------------------------------------

    def collect(self, now_ns=None, full_scan=None):
        cur = self.sample(now_ns=now_ns, full_scan=full_scan)
        snap = derive(self.static, self.prev, cur, with_procs=False)
        # The process table changes only when it is swept, unless a DRM
        # client reports usage (its GPU/ANE % moves every refresh).
        key = (self.proc_sort, self.proc_limit)
        moving = any(c["engine_util"] for c in snap["drm"]["clients"])
        if cur["procs"] is None:
            self._procs_snap = None
        elif cur.get("procs_swept") or moving or key != self._procs_key \
                or self._procs_snap is None:
            self._procs_snap = derive_procs(cur["procs"], snap["drm"]["clients"],
                                            self.proc_sort, self.proc_limit,
                                            snap["gpu"]["drivers"])
            self._procs_key = key
        snap["procs"] = self._procs_snap
        self.prev = cur
        return snap


def _pct(num, den):
    if den is None or den <= 0 or num is None:
        return None
    return max(0.0, 100.0 * num / den)


def _short_label(label, kind):
    if not label:
        return label
    for suffix in (" Power", " Temperature", " Temp"):
        if kind in ("power", "temp") and label.endswith(suffix) and len(label) > len(suffix):
            return label[:-len(suffix)]
    return label


SENSOR_SCALE = {"power": 1e-6, "temp": 1e-3, "fan": 1.0, "in": 1e-3, "curr": 1e-3}
SENSOR_UNIT = {"power": "W", "temp": "C", "fan": "rpm", "in": "V", "curr": "A"}


def derive(static, prev, cur, sort="cpu", limit=20, with_procs=True):
    """Two raw samples -> snapshot dict. With prev=None, rates are None.
    sort/limit select the rows of the process table (limit None = all)."""
    dt_ns = (cur["t_ns"] - prev["t_ns"]) if prev else None
    dt = dt_ns / 1e9 if dt_ns else None
    snap = {"schema": SCHEMA, "version": VERSION, "time": cur["wall"],
            "interval_s": dt,
            "host": {"model": static["model"], "kernel": static["kernel"]}}

    # CPU
    cores = []
    cpu_by = {}
    for c, (busy, total) in sorted((k, v) for k, v in cur["cpu"].items() if k != "all"):
        u = None
        if prev and c in prev["cpu"]:
            pb, pt = prev["cpu"][c]
            u = _pct(busy - pb, total - pt)
        cpu_by[c] = u
    clusters = []
    for pol in static["clusters"]:
        f = cur["freq"].get(pol["policy"]) if pol["policy"] else None
        avg = None
        if f and f["tis"] is not None and prev and prev["freq"].get(pol["policy"], {}).get("tis"):
            ptis = prev["freq"][pol["policy"]]["tis"]
            num = den = 0
            for khz, t in f["tis"].items():
                d = t - ptis.get(khz, 0)
                if d > 0:
                    num += khz * d
                    den += d
            if den:
                avg = num / den / 1000.0
        us = [cpu_by.get(c) for c in pol["cpus"] if cpu_by.get(c) is not None]
        name = pol["name"]
        for c in pol["cpus"]:
            if c in cpu_by:
                cores.append({"cpu": c, "cluster": name, "util": cpu_by[c]})
        clusters.append({
            "name": name, "type": pol["type"], "cpus": pol["cpus"],
            "util": sum(us) / len(us) if us else None,
            "freq_mhz": f["cur_khz"] / 1000.0 if f and f["cur_khz"] else None,
            "freq_avg_mhz": avg,
            "freq_min_mhz": pol["min_khz"] / 1000.0 if pol["min_khz"] else None,
            "freq_max_mhz": pol["max_khz"] / 1000.0 if pol["max_khz"] else None,
        })
    tot = None
    if prev and "all" in cur["cpu"] and "all" in prev["cpu"]:
        tot = _pct(cur["cpu"]["all"][0] - prev["cpu"]["all"][0],
                   cur["cpu"]["all"][1] - prev["cpu"]["all"][1])
    snap["cpu"] = {"util": tot, "loadavg": cur["loadavg"], "clusters": clusters, "cores": cores}

    # DRM clients: per-engine utilisation from busy-ns deltas.
    clients = []
    for key, c in cur["drm"].items():
        p = prev["drm"].get(key) if prev else None
        util = {}
        for eng, ns in c["engines"].items():
            u = None
            if p and eng in p["engines"]:
                d_t = c["t_ns"] - p["t_ns"]
                cap = c["capacity"].get(eng, 1) or 1
                if d_t > 0 and ns >= p["engines"][eng]:
                    u = min(100.0, 100.0 * (ns - p["engines"][eng]) / d_t / cap)
            util[eng] = u
        clients.append({
            "pid": c["pid"], "pids": c["pids"], "comm": c["comm"], "user": c["user"],
            "driver": c["driver"], "device": c["device"], "client_id": c["client_id"],
            "stats": c["stats"], "engines_ns": c["engines"], "engine_util": util,
            "capacity": c["capacity"], "memory": c["memory"],
        })
    clients.sort(key=lambda x: (-(sum(v for v in x["engine_util"].values() if v) or 0),
                                x["pid"]))
    snap["drm"] = {"clients": clients, "root": os.geteuid() == 0,
                   "procs_readable": cur["drm_scan"]["readable"],
                   "procs_unreadable": cur["drm_scan"]["unreadable"]}

    # ANE: device-wide counters plus fdinfo clients of driver "ane".
    ane = static["ane"]
    devs = []
    for d, a in zip(ane["devices"], cur["ane"]):
        st = a["stats"] or {}
        busy_pct = jobs_s = None
        pa = None
        if prev:
            for pd, pv in zip(static["ane"]["devices"], prev["ane"]):
                if pd["stats"] == d["stats"]:
                    pa = pv["stats"] or {}
        if pa is not None and dt_ns and isinstance(st.get("busy_ns"), int) \
                and isinstance(pa.get("busy_ns"), int) and st["busy_ns"] >= pa["busy_ns"]:
            busy_pct = min(100.0, 100.0 * (st["busy_ns"] - pa["busy_ns"]) / dt_ns)
        if pa is not None and dt and isinstance(st.get("jobs"), int) \
                and isinstance(pa.get("jobs"), int) and st["jobs"] >= pa["jobs"]:
            jobs_s = (st["jobs"] - pa["jobs"]) / dt
        devs.append({"name": d["name"], "busy_pct": busy_pct, "jobs_per_s": jobs_s,
                     "busy_ns": st.get("busy_ns"), "jobs": st.get("jobs"),
                     "counters": st, "runtime_status": a["runtime_status"],
                     "wedged": a["wedged"]})
    ane_clients = [c for c in clients if c["driver"] == "ane"]
    snap["ane"] = {"state": ane["state"], "devices": devs,
                   "dt_nodes": [d["node"] for d in ane["dt_nodes"]],
                   "clients": ane_clients}

    # GPU: devices bound to a GPU driver; utilisation only from fdinfo.
    gpu_devs = sorted({d["driver"] for n, d in static["drm_devices"].items()
                       if d["class"] == "drm" and n.startswith("renderD") and d["driver"]})
    gclients = [c for c in clients if c["driver"] in gpu_devs]
    engines = {}
    any_engine = False
    for c in gclients:
        for eng, u in c["engine_util"].items():
            any_engine = True
            if u is not None:
                engines[eng] = engines.get(eng, 0.0) + u
            else:
                engines.setdefault(eng, None)
    if not gpu_devs:
        gstate = "absent"
    elif any_engine:
        gstate = "ok"
    elif gclients:
        gstate = "not-reported"     # clients visible, driver exposes no drm-engine-* keys
    else:
        gstate = "no-clients"
    engines = {k: (min(100.0, v) if v is not None else None) for k, v in engines.items()}
    busy = [v for v in engines.values() if v is not None]
    snap["gpu"] = {"state": gstate, "drivers": gpu_devs,
                   "engines": engines,
                   # the busiest engine, as one number for history and exporters
                   "busy_pct": max(busy) if busy else None,
                   "clients": gclients,
                   "complete": snap["drm"]["root"]}

    # Sensors
    sensors = []
    for sen in static["hwmon"]:
        v = cur["hwmon"].get(sen["path"])
        if v is None:
            continue
        sensors.append({"chip": sen["chip"], "sensor": sen["sensor"], "kind": sen["kind"],
                        "label": sen["label"], "value": v * SENSOR_SCALE[sen["kind"]],
                        "unit": SENSOR_UNIT[sen["kind"]]})
    snap["sensors"] = sensors
    bat = None
    ac = None
    for p in cur["power_supplies"]:
        if p["type"] == "Battery" and bat is None:
            bat = {"capacity": p["capacity"], "status": p["status"],
                   "power_w": p["power_now"] / 1e6 if p["power_now"] is not None else None,
                   "voltage_v": p["voltage_now"] / 1e6 if p["voltage_now"] is not None else None,
                   "current_a": p["current_now"] / 1e6 if p["current_now"] is not None else None}
        elif p["type"] == "Mains" and ac is None:
            ac = p["online"]
    snap["battery"] = bat
    snap["ac_online"] = ac

    # Memory
    mi = cur["meminfo"]
    total = mi.get("MemTotal")
    avail = mi.get("MemAvailable")
    snap["memory"] = {
        "total": total, "available": avail,
        "used": total - avail if total is not None and avail is not None else None,
        "swap_total": mi.get("SwapTotal"),
        "swap_used": (mi["SwapTotal"] - mi["SwapFree"]) if "SwapTotal" in mi and "SwapFree" in mi else None,
        "zswap_pool": mi.get("Zswap"), "zswapped": mi.get("Zswapped"),
        "swaps": cur["swaps"], "zram": cur["zram"],
    }
    snap["pressure"] = cur["psi"]

    # Network and disk throughput
    def rates(key):
        out = {}
        tot = [None, None]
        for name, (a, b) in sorted(cur.get(key, {}).items()):
            pa = prev.get(key, {}).get(name) if prev else None
            ra = rb = None
            if pa and dt and a >= pa[0] and b >= pa[1]:
                ra, rb = (a - pa[0]) / dt, (b - pa[1]) / dt
                tot = [(tot[0] or 0.0) + ra, (tot[1] or 0.0) + rb]
            out[name] = (a, b, ra, rb)
        return out, tot
    nets, ntot = rates("net")
    snap["net"] = {"rx_bps": ntot[0], "tx_bps": ntot[1],
                   "ifaces": {n: {"rx_bytes": v[0], "tx_bytes": v[1], "rx_bps": v[2],
                                  "tx_bps": v[3]} for n, v in nets.items()}}
    disks, dtot = rates("disk")
    snap["disk"] = {"read_bps": dtot[0], "write_bps": dtot[1],
                    "disks": {n: {"read_bytes": v[0], "written_bytes": v[1],
                                  "read_bps": v[2], "write_bps": v[3]}
                              for n, v in disks.items()}}

    # Top processes, with GPU and ANE use from the DRM clients they own.
    if with_procs:
        snap["procs"] = derive_procs(cur.get("procs"), clients, sort, limit, gpu_devs)
    return snap


PROC_SORTS = ("cpu", "mem", "gpu", "ane", "pid")


def derive_procs(rows, clients, sort="cpu", limit=20, gpu_drivers=()):
    """Merge DRM client usage into the process table, sort, cut to `limit`.

    GPU % of a process: for each GPU client it owns, its busiest engine,
    summed over its clients (capped at 100). ANE %: its drm-engine-ane time.
    None means no DRM client of that kind; "n/a" in the UI means a client
    whose driver prints no usage keys.
    """
    if rows is None:
        return None
    use = {}
    for c in clients:
        if c["driver"] == "ane":
            kind = "ane"
        elif c["driver"] in gpu_drivers:
            kind = "gpu"
        else:
            continue        # display-only DRM devices and the like
        d = use.setdefault(c["pid"], {"gpu": None, "ane": None,
                                      "gpu_open": False, "ane_open": False})
        d[kind + "_open"] = True
        vals = [v for v in c["engine_util"].values() if v is not None]
        if vals:
            v = vals[0] if kind == "ane" else max(vals)
            d[kind] = min(100.0, (d[kind] or 0.0) + v)
    none = {"gpu": None, "ane": None, "gpu_open": False, "ane_open": False}

    def dev(r, kind):
        u = use.get(r["pid"], none)
        return (-(u[kind] or 0.0), not u[kind + "_open"], -(r["cpu"] or 0.0))
    keys = {"cpu": lambda r: -(r["cpu"] or 0.0),
            "mem": lambda r: -r["rss"],
            "gpu": lambda r: dev(r, "gpu"),
            "ane": lambda r: dev(r, "ane"),
            "pid": lambda r: r["pid"]}
    key = keys.get(sort, keys["cpu"])
    # Only the rows that will be shown are copied.
    if limit is None or limit >= len(rows):
        top = sorted(rows.values(), key=key)
    else:
        top = heapq.nsmallest(limit, rows.values(), key=key)
    out = []
    for r in top:
        row = dict(r)
        row.update(use.get(r["pid"], none))
        out.append(row)
    return {"sort": sort, "count": len(rows), "rows": out}


# --------------------------------------------------------------------------
# Rendering: snapshot -> lines of (text, style) segments.
# The same renderer feeds curses and the plain-text --once output.
# --------------------------------------------------------------------------

BLOCKS = " ▏▎▍▌▋▊▉█"


def bar(pct, width, ascii_only=False, fill=" "):
    if pct is None:
        return ("·" if not ascii_only else ".") * width
    pct = max(0.0, min(100.0, pct))
    if ascii_only:
        n = int(round(pct / 100.0 * width))
        return "#" * n + "." * (width - n)
    eighths = int(round(pct / 100.0 * width * 8))
    full, part = divmod(eighths, 8)
    s = "█" * full
    if full < width:
        s += BLOCKS[part] if part else fill
        s += fill * (width - full - 1)
    return s[:width]


def fmt_pct(v, w=5):
    return ("-" if v is None else f"{v:.0f}%").rjust(w)


def fmt_bytes(n):
    if n is None:
        return "-"
    for unit, div in (("GiB", 1024 ** 3), ("MiB", 1024 ** 2), ("KiB", 1024)):
        if abs(n) >= div:
            return f"{n / div:.2f} {unit}" if unit == "GiB" else f"{n / div:.0f} {unit}"
    return f"{n} B"


def fmt_mhz(v):
    return "-" if v is None else f"{v:.0f}"


def level_style(pct, lo=50, hi=80):
    """good / warn / bad by thresholds; dim when there is no value."""
    if pct is None:
        return "dim"
    if pct >= hi:
        return "bad"
    if pct >= lo:
        return "warn"
    return "good"


def fmt_gib(n):
    return "-" if n is None else f"{n / 1024 ** 3:.1f} GiB"


# ---- panels ---------------------------------------------------------------
#
# The screen is a header line, bordered panels (two columns from TWO_COLUMNS
# wide, one column below), the process table full-width, and a footer. On
# short terminals LEVELS condense the panels step by step until the process
# table has room. Styles carry meaning, not colours; the curses UI and the
# ANSI writer map them (and NO_COLOR / monochrome terminals get attributes
# only).

TWO_COLUMNS = 100
BOX_U = {"tl": "╭", "tr": "╮", "bl": "╰", "br": "╯", "h": "─", "v": "│", "x": "┼"}
BOX_A = {"tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "-", "v": "|", "x": "+"}

# Condensing steps, least useful first. spark: sparkline rows; psi: memory
# pressure row; merge: ANE and GPU share one panel; power_rows: rows of
# power sensors.
LEVELS = [
    {"sensors": True, "io": True, "cores": True, "spark": 2, "psi": True, "battery": True,
     "merge": False, "power_rows": 3},
    {"sensors": True, "io": True, "cores": True, "spark": 1, "psi": True, "battery": True,
     "merge": False, "power_rows": 3},
    {"sensors": False, "io": True, "cores": True, "spark": 1, "psi": True, "battery": True,
     "merge": False, "power_rows": 3},
    {"sensors": False, "io": False, "cores": True, "spark": 1, "psi": True, "battery": True,
     "merge": False, "power_rows": 3},
    {"sensors": False, "io": False, "cores": False, "spark": 1, "psi": True, "battery": True,
     "merge": False, "power_rows": 2},
    {"sensors": False, "io": False, "cores": False, "spark": 0, "psi": True, "battery": False,
     "merge": True, "power_rows": 1},
    {"sensors": False, "io": False, "cores": False, "spark": 0, "psi": False, "battery": False,
     "merge": True, "power_rows": 1},
    {"sensors": False, "io": False, "cores": False, "spark": 0, "psi": False, "battery": False,
     "merge": True, "power_rows": 1, "mem_rows": 1, "merge_pm": True},
]
MIN_PROC_ROWS = 3


def seg_len(segs):
    return sum(len(t) for t, _ in segs)


def fit(segs, w):
    """Cut or pad a row of segments to exactly w characters."""
    out, n = [], 0
    for t, st in segs:
        if n >= w:
            break
        t = t[:w - n]
        out.append((t, st))
        n += len(t)
    if n < w:
        out.append((" " * (w - n), None))
    return out


def gauge(pct, w, ascii_only=False, lo=50, hi=80):
    """A bar of w cells: the filled part coloured by level, the rest dotted."""
    if w <= 0:
        return []
    s = bar(pct, w, ascii_only, "·" if not ascii_only else ".")
    rest = len(s) - len(s.rstrip("·."))
    st = level_style(pct, lo, hi)
    return [(s[:w - rest], st), (s[w - rest:], "dim")]


def spark_rows(values, w, hi, rows, ascii_only=False, lo=0.0):
    """One or two rows of sparkline (two rows: 16 levels), scaled lo..hi."""
    vals = list(values)[-w:]
    if lo:
        vals = [None if v is None else max(0.0, v - lo) for v in vals]
        hi = hi - lo
    pad = w - len(vals)
    if rows <= 1:
        return [" " * pad + sparkline(vals, len(vals), hi, ascii_only)]
    chars = SPARKS_ASCII if ascii_only else SPARKS
    top, bot = [], []
    for v in vals:
        if v is None:
            top.append(" ")
            bot.append(" ")
            continue
        lvl = max(0, min(16, int(round(16 * v / hi)))) if hi > 0 else 0
        top.append(chars[max(0, lvl - 8)])
        bot.append(chars[min(8, lvl)] if lvl else chars[0])
    return [" " * pad + "".join(top), " " * pad + "".join(bot)]


def temp_style(c):
    return "bad" if c >= 80 else "warn" if c >= 65 else "value"


class Panel:
    def __init__(self, title, note=None, mood="normal"):
        self.title = title
        self.note = note or []
        self.mood = mood            # "normal", "quiet" (idle) or "active"/"hot" (busy)
        self.rows = []

    def add(self, *segs):
        self.rows.append(list(segs))
        return self

    @property
    def height(self):
        return len(self.rows) + 2

    def lines(self, width, B):
        border = {"quiet": "dim", "active": "active", "hot": "warn"}.get(self.mood, "border")
        tstyle = {"quiet": "dim", "active": "active", "hot": "warn"}.get(self.mood, "ptitle")
        iw = width - 4
        top = [(B["tl"] + B["h"] + " ", border), (self.title, tstyle)]
        room = max(0, width - 6 - len(self.title) - 2)
        note = self.note
        if seg_len(note) > room:
            note = fit(note, room)
        if note and seg_len(note):
            top += [("  ", None)] + note
        used = seg_len(top)
        top.append((" " + B["h"] * max(0, width - used - 2) + B["tr"], border))
        out = [fit(top, width)]
        for r in self.rows:
            out.append([(B["v"] + " ", border)] + fit(r, iw) + [(" " + B["v"], border)])
        out.append([(B["bl"] + B["h"] * (width - 2) + B["br"], border)])
        return out


def _cpu_panel(snap, iw, opts, history, A):
    cpu = snap["cpu"]
    u = cpu["util"]
    note = [(fmt_pct(u).strip(), level_style(u))]
    la = cpu["loadavg"]
    if la:
        ncpu = max(1, len(cpu["cores"]))
        note += [("  load ", "label"), (" ".join(f"{x:.2f}" for x in la),
                                        level_style(100 * la[0] / ncpu, 70, 100))]
    p = Panel("CPU", note)
    avg_w = 11 if iw >= 52 else 0
    gw = min(48, max(6, iw - 9 - 5 - 10 - avg_w))
    for cl in cpu["clusters"]:
        cpus = cl["cpus"]
        rng = f"{cpus[0]}-{cpus[-1]}" if len(cpus) > 1 else str(cpus[0])
        segs = [(f"{cl['name']:<3}", "head"), (f"{rng:<6}", "label")]
        segs += gauge(cl["util"], gw, A)
        segs += [(fmt_pct(cl["util"]), level_style(cl["util"])),
                 (f" {fmt_mhz(cl['freq_mhz']):>5}", "value"), (" MHz", "label")]
        if avg_w and cl["freq_avg_mhz"] is not None:
            segs += [("  avg ", "label"), (f"{cl['freq_avg_mhz']:>4.0f}", "value")]
        p.add(*segs)
    if opts["cores"] and cpu["cores"]:
        per = max(1, (iw + 2) // 14)    # "NN " + 5-cell gauge + " NN%" + gap
        cores = cpu["cores"]
        for i in range(0, len(cores), per):
            segs = []
            for c in cores[i:i + per]:
                if segs:
                    segs.append(("  ", None))
                segs += [(f"{c['cpu']:>2} ", "label")] + gauge(c["util"], 5, A)
                segs.append((fmt_pct(c["util"], 4), level_style(c["util"])))
            p.add(*segs)
    if opts["spark"] and history is not None and history.n:
        for i, row in enumerate(spark_rows(history.vals["cpu"], iw - 5, 100.0, opts["spark"], A)):
            p.add(("hist " if i == 0 else "     ", "label"), (row, "good"))
    return p


def _mem_panel(snap, iw, opts, A):
    m = snap["memory"]
    mp = _pct(m["used"], m["total"])
    st = level_style(mp, 75, 90)
    p = Panel("Memory", [(f"{fmt_pct(mp).strip()} used", st)])
    gw = max(6, iw - 5 - 5 - 22)
    p.add(("used ", "label"), *gauge(mp, gw, A, 75, 90), (fmt_pct(mp), st),
          (f"  {fmt_gib(m['used'])} / {fmt_gib(m['total'])}", "value"))
    if opts.get("mem_rows", 9) <= 1:
        return p
    items = [[("avail ", "label"), (fmt_gib(m["available"]), "value")]]
    if m["swap_total"]:
        items.append([("swap ", "label"),
                      (f"{fmt_gib(m['swap_used'])} / {fmt_gib(m['swap_total'])}", "value")])
    for z, v in sorted(m["zram"].items()):
        if v["orig"]:
            items.append([(f"{z} ", "label"), (f"{fmt_bytes(v['orig'])}", "value"),
                          (" in ", "label"), (fmt_bytes(v["used"]), "value")])
    if m["zswapped"]:
        items.append([("zswap ", "label"), (fmt_bytes(m["zswapped"]), "value"),
                      (" in ", "label"), (fmt_bytes(m["zswap_pool"]), "value")])
    _flow_rows(p, items, iw)
    pr = snap["pressure"]
    if opts["psi"] and pr:
        segs = [("PSI  ", "label")]
        for res, short in (("cpu", "cpu"), ("memory", "mem"), ("io", "io")):
            if res not in pr:
                continue
            some = pr[res].get("some", {}).get("avg10")
            full = pr[res].get("full", {}).get("avg10")
            segs.append((f"{short} ", "label"))
            for i, v in enumerate((some, full)):
                if v is None or (res == "cpu" and i == 1 and not v):
                    continue
                if i:
                    segs.append(("/", "label"))
                segs.append((f"{v:.2f}", "bad" if v >= 10 else "warn" if v >= 1 else "value"))
            segs.append(("  ", None))
        p.add(*segs)
    return p


def _flow_rows(p, items, iw, gap=2):
    row = []
    for segs in items:
        w = seg_len(segs)
        if row and seg_len(row) + gap + w > iw:
            p.add(*row)
            row = []
        if row:
            row.append((" " * gap, None))
        row += segs
    if row:
        p.add(*row)


ANE_MSG = {"absent": "no Neural Engine in the device tree",
           "disabled": "Neural Engine disabled in the device tree",
           "driver-not-loaded": "Neural Engine present, driver not loaded",
           "no-stats": "driver bound, but no ane_stats (stats=0 or older driver)"}


def _ane_rows(p, snap, iw, opts, history, A, prefix=""):
    ane = snap["ane"]
    if ane["state"] != "active":
        p.add((prefix, "label"), (ANE_MSG.get(ane["state"], ane["state"]), "dim"))
        return 0.0
    busy = 0.0
    for d in ane["devices"]:
        b = d["busy_pct"]
        busy = max(busy, b or 0.0)
        js = "-" if d["jobs_per_s"] is None else f"{d['jobs_per_s']:.0f}"
        gw = max(6, iw - len(prefix) - 5 - 5 - 15 - 11)
        segs = [(prefix or "busy ", "label")] + gauge(b, gw, A)
        segs += [(fmt_pct(b), level_style(b)), (f"  {js:>5}", "value"), (" jobs/s", "label"),
                 (f"  {d['runtime_status'] or '?'}", "dim")]
        if d["wedged"]:
            segs.append(("  WEDGED", "bad"))
        p.add(*segs)
    if not prefix:
        for c in ane["clients"][:2]:
            u = c["engine_util"].get("ane")
            segs = [("user ", "label"), (f"{c['pid']} ", "label"),
                    (f"{(c['comm'] or '?')[:20]} ", "value"),
                    (fmt_pct(u).strip() if "ane" in c["engine_util"] else "n/a",
                     level_style(u))]
            mem = _client_mem(c)
            if mem is not None:
                segs += [("  ", None), (fmt_bytes(mem), "value")]
            p.add(*segs)
        if opts["spark"] and history is not None and history.n:
            for i, row in enumerate(spark_rows(history.vals["ane"], iw - 5, 100.0,
                                               opts["spark"], A)):
                p.add(("hist " if i == 0 else "     ", "label"),
                      (row, "good" if busy >= 1 else "dim"))
    return busy


def _gpu_rows(p, snap, iw, opts, history, A, prefix=""):
    g = snap["gpu"]
    drv = "/".join(g["drivers"])
    if g["state"] == "absent":
        p.add((prefix, "label"), ("no GPU render node", "dim"))
        return 0.0
    if g["state"] == "not-reported":
        msg = f"{drv}: utilisation not reported by driver"
        more = f"({len(g['clients'])} open clients)"
        if len(prefix) + len(msg) + 2 + len(more) <= iw:
            p.add((prefix, "label"), (msg, "dim"), ("  " + more, "dim"))
        else:
            p.add((prefix, "label"), (msg, "dim"))
            p.add((" " * len(prefix), None), (more, "dim"))
        return 0.0
    if g["state"] == "no-clients":
        p.add((prefix, "label"), (f"{drv}: no readable clients", "dim"))
        return 0.0
    busy = g.get("busy_pct") or 0.0
    if prefix:
        segs = [(prefix, "label")]
        for eng, u in sorted(g["engines"].items()):
            segs += [(f"{eng} ", "label"), (fmt_pct(u).strip(), level_style(u)), ("  ", None)]
        p.add(*segs)
        return busy
    lw = max([len(e) for e in g["engines"]] + [4]) + 1
    gw = max(6, iw - lw - 5)
    for eng, u in sorted(g["engines"].items()):
        p.add((f"{eng:<{lw}}", "label"), *gauge(u, gw, A), (fmt_pct(u), level_style(u)))
    if opts["spark"] and history is not None and history.n:
        for i, row in enumerate(spark_rows(history.vals["gpu"], iw - 5, 100.0,
                                           opts["spark"], A)):
            p.add(("hist " if i == 0 else "     ", "label"),
                  (row, "good" if busy >= 1 else "dim"))
    p.add((f"{len(g['clients'])} clients{'' if g['complete'] else ' (own processes)'}",
           "dim"))
    return busy


def _mood(busy):
    return "quiet" if busy < 1 else "hot" if busy >= 50 else "active"


def _ane_panel(snap, iw, opts, history, A):
    p = Panel("ANE")
    busy = _ane_rows(p, snap, iw, opts, history, A)
    ane = snap["ane"]
    if ane["state"] == "active":
        d = ane["devices"][0]
        p.note = [(fmt_pct(d["busy_pct"]).strip(), level_style(d["busy_pct"]))]
        if d["jobs_per_s"] is not None:
            p.note += [("  ", None), (f"{d['jobs_per_s']:.0f}", "value"), (" jobs/s", "label")]
    p.mood = _mood(busy)
    return p


def _gpu_panel(snap, iw, opts, history, A):
    p = Panel("GPU")
    busy = _gpu_rows(p, snap, iw, opts, history, A)
    g = snap["gpu"]
    if g["state"] == "ok":
        p.note = [(fmt_pct(g.get("busy_pct")).strip(), level_style(g.get("busy_pct")))]
    p.mood = _mood(busy)
    return p


def _accel_panel(snap, iw, opts, history, A):
    p = Panel("ANE / GPU")
    b1 = _ane_rows(p, snap, iw, opts, history, A, prefix="ANE ")
    b2 = _gpu_rows(p, snap, iw, opts, history, A, prefix="GPU ")
    p.mood = _mood(max(b1, b2))
    return p


def _power_panel(snap, iw, opts, history, A):
    sens = snap["sensors"]
    pw = [s for s in sens if s["kind"] == "power" and s["label"]]
    p = Panel("Power")
    if pw:
        p.note = [(f"{pw[0]['value']:.1f} W", "value"),
                  (" " + _short_label(pw[0]["label"], "power").lower(), "label")]
        per = 2 if iw >= 56 else 1
        cw = (iw - 2 * (per - 1)) // per
        for i in range(0, min(len(pw), per * opts["power_rows"]), per):
            segs = []
            for s in pw[i:i + per]:
                if segs:
                    segs.append(("  ", None))
                lab = _short_label(s["label"], "power")[:cw - 9]
                segs += [(f"{lab:<{cw - 9}}", "label"), (f"{s['value']:>7.2f} W", "value")]
            p.add(*segs)
    else:
        p.add(("no SMC power sensors", "dim"))
    b = snap["battery"]
    if b and opts["battery"]:
        segs = [("battery ", "label"),
                (f"{b['capacity']}%" if b["capacity"] is not None else "?", "value"),
                (f"  {b['status'] or '?'}", "label")]
        if b["power_w"] is not None:
            segs += [("  ", None), (f"{b['power_w']:.2f} W", "value")]
        if snap["ac_online"] is not None:
            segs.append(("  AC " + ("online" if snap["ac_online"] else "offline"), "label"))
        p.add(*segs)
    if pw and opts["spark"] and history is not None and history.n:
        vals = [v for v in history.vals["power"] if v is not None]
        hi = max(vals) if vals else 1.0
        # Scaled from just below the window's minimum, so changes are visible
        # on top of the machine's base load; the range is printed beside it.
        lo = min(vals) * 0.9 if vals else 0.0
        rows = spark_rows(history.vals["power"], iw - 5 - 13, max(hi, lo + 0.1), opts["spark"],
                          A, lo=lo)
        for i, row in enumerate(rows):
            tail = (f" max {hi:5.1f} W" if i == len(rows) - 1 else
                    f" min {min(vals):5.1f} W" if vals else " " * 13)
            p.add(("hist " if i == 0 else "     ", "label"), (row, "good"), (tail, "label"))
    return p


def _sensors_panel(snap, iw, opts, A):
    sens = snap["sensors"]
    tm = [s for s in sens if s["kind"] == "temp" and s["label"]]
    fans = [s for s in sens if s["kind"] == "fan"]
    el = [s for s in sens if s["kind"] in ("in", "curr") and s["label"]]
    if not (tm or fans or el):
        return None
    hot = max([s["value"] for s in tm] or [0])
    p = Panel("Sensors", [(f"max {hot:.0f}" + ("°C" if not A else "C"), temp_style(hot))]
              if tm else None)
    per = 2 if iw >= 50 else 1
    cw = (iw - 2 * (per - 1)) // per
    unit = "°C" if not A else "C"
    cells = [(_tlabel(s), f"{s['value']:.1f}{unit}", temp_style(s["value"])) for s in tm]
    cells += [((s["label"] or s["sensor"]), f"{s['value']:.0f} rpm", "value") for s in fans]
    cells += [(s["label"], f"{s['value']:.2f} {s['unit']}", "value") for s in el]
    for i in range(0, len(cells), per):
        segs = []
        for lab, val, st in cells[i:i + per]:
            if segs:
                segs.append(("  ", None))
            lw = cw - 10
            segs += [(f"{lab[:lw]:<{lw}}", "label"), (f"{val:>10}", st)]
        p.add(*segs)
    return p


def _io_panel(snap, iw, opts, A):
    n, dk = snap.get("net"), snap.get("disk")
    if not ((n and n["ifaces"]) or (dk and dk["disks"])):
        return None
    p = Panel("Network / Disk")
    if n and n["ifaces"]:
        p.add(("net   ", "label"), ("rx ", "label"), (f"{fmt_rate(n['rx_bps']):>11}", "value"),
              ("   tx ", "label"), (f"{fmt_rate(n['tx_bps']):>11}", "value"))
    if dk and dk["disks"]:
        p.add(("disk  ", "label"), ("rd ", "label"), (f"{fmt_rate(dk['read_bps']):>11}", "value"),
              ("   wr ", "label"), (f"{fmt_rate(dk['write_bps']):>11}", "value"))
    return p


def _stack(panels, width, B, target=None):
    """Panels above each other; the last one grows to `target` lines."""
    panels = [p for p in panels if p is not None]
    if target is not None and panels:
        extra = target - sum(p.height for p in panels)
        for _ in range(max(0, extra)):
            panels[-1].add()
    out = []
    for p in panels:
        out += p.lines(width, B)
    return out


def _body(snap, width, B, opts, history, A):
    iw2 = lambda w: w - 4    # noqa: E731  (inner width of a panel)
    if width >= TWO_COLUMNS:
        lw = width // 2
        rw = width - lw
        left = [_cpu_panel(snap, iw2(lw), opts, history, A), _mem_panel(snap, iw2(lw), opts, A)]
        if opts["io"]:
            left.append(_io_panel(snap, iw2(lw), opts, A))
        if opts["merge"]:
            right = [_accel_panel(snap, iw2(rw), opts, history, A)]
        else:
            right = [_ane_panel(snap, iw2(rw), opts, history, A),
                     _gpu_panel(snap, iw2(rw), opts, history, A)]
        right.append(_power_panel(snap, iw2(rw), opts, history, A))
        if opts["sensors"]:
            right.append(_sensors_panel(snap, iw2(rw), opts, A))
        left = [p for p in left if p is not None]
        right = [p for p in right if p is not None]
        h = max(sum(p.height for p in left), sum(p.height for p in right))
        L = _stack(left, lw, B, h)
        R = _stack(right, rw, B, h)
        return [a + b for a, b in zip(L, R)]
    iw = iw2(width)
    panels = [_cpu_panel(snap, iw, opts, history, A)]
    if opts["merge"]:
        panels.append(_accel_panel(snap, iw, opts, history, A))
    else:
        panels += [_ane_panel(snap, iw, opts, history, A), _gpu_panel(snap, iw, opts, history, A)]
    if opts.get("merge_pm"):
        pw, mem = _power_panel(snap, iw, opts, history, A), _mem_panel(snap, iw, opts, A)
        both = Panel("Power / Memory", pw.note + [("  ", None)] + mem.note)
        both.rows = pw.rows + mem.rows
        panels.append(both)
    else:
        panels += [_power_panel(snap, iw, opts, history, A), _mem_panel(snap, iw, opts, A)]
    if opts["io"]:
        panels.append(_io_panel(snap, iw, opts, A))
    if opts["sensors"]:
        panels.append(_sensors_panel(snap, iw, opts, A))
    return _stack(panels, width, B)


PROC_COLS = (("pid", "PID", 7, ">"), (None, "USER", 9, "<"), (None, "COMMAND", 0, "<"),
             ("cpu", "CPU%", 6, ">"), ("mem", "RSS", 9, ">"), ("gpu", "GPU%", 5, ">"),
             ("ane", "ANE%", 5, ">"))


def _procs_lines(pt, rows, width, B, root, A=False):
    iw = width - 4
    fixed = sum(c[2] for c in PROC_COLS) + 3 * (len(PROC_COLS) - 1)
    cmd_w = max(8, iw - fixed)
    widths = [c[2] or cmd_w for c in PROC_COLS]
    sep = (" " + B["v"] + " ", "border")
    sort = pt["sort"]
    dot = " - " if A else " · "
    p = Panel("Processes", [(f"{pt['count']}", "value"), (dot + "sorted by ", "label"),
                            ({"mem": "RSS"}.get(sort, sort.upper()), "head"),
                            ("" if root else dot + "GPU/ANE: own processes only", "label")])
    head = []
    for i, (key, name, _, align) in enumerate(PROC_COLS):
        if i:
            head.append(sep)
        text = f"{name:>{widths[i]}}" if align == ">" else f"{name:<{widths[i]}}"
        head.append((text, "head" if key == sort else "label"))
    p.add(*head)
    rule = B["h"] * widths[0]
    for w in widths[1:]:
        rule += B["h"] + B["x"] + B["h"] + B["h"] * w
    p.add((rule, "border"))
    for r in pt["rows"][:rows]:
        name = r["comm"] or "?"
        if r.get("kthread"):
            name = f"[{name}]"
        cpu = r["cpu"]
        gpu = "" if not r["gpu_open"] else ("n/a" if r["gpu"] is None else f"{r['gpu']:.0f}")
        ane = "" if not r["ane_open"] else ("n/a" if r["ane"] is None else f"{r['ane']:.0f}")
        cells = [(f"{r['pid']:>{widths[0]}}", "label"),
                 (f"{(r['user'] or '?')[:widths[1]]:<{widths[1]}}", "label"),
                 (f"{name[:widths[2]]:<{widths[2]}}", "value"),
                 (("-" if cpu is None else f"{cpu:.1f}").rjust(widths[3]),
                  level_style(min(100.0, cpu)) if cpu and cpu >= 1 else "label"),
                 (("-" if r.get("kthread") else fmt_bytes(r["rss"])).rjust(widths[4]), "value"),
                 (gpu.rjust(widths[5]), level_style(r["gpu"]) if r["gpu"] else "dim"),
                 (ane.rjust(widths[6]), level_style(r["ane"]) if r["ane"] else "dim")]
        segs = []
        for i, c in enumerate(cells):
            if i:
                segs.append(sep)
            segs.append(c)
        p.add(*segs)
    return p.lines(width, B)


def render(snap, width=100, ascii_only=False, hostname=None, show_cores=True, self_stats=None,
           history=None, height=None, proc_rows=10, footer_extra=0, state=None):
    """Snapshot -> lines of (text, style) segments.

    With height, panels are condensed (LEVELS) until the process table gets
    at least MIN_PROC_ROWS rows, and the table fills the rest; otherwise it
    shows proc_rows rows. state (a dict kept by the caller) remembers the
    condensing level between frames so a frame usually renders once.
    """
    A = ascii_only
    B = BOX_A if A else BOX_U
    h = snap["host"]
    iv = snap["interval_s"]
    header = [("astop", "ptitle")]
    if hostname:
        header += [("  " + hostname, "head")]
    header += [(f"  {h['model'] or '?'}", "value"), (f"  {h['kernel'] or ''}", "label"),
               (f"  {time.strftime('%H:%M:%S', time.localtime(snap['time']))}", "value"),
               (f"  {('%.1fs' % iv) if iv else 'first sample'}", "label")]
    d = snap["drm"]
    foot = []
    if self_stats:
        foot.append((f"astop {self_stats['cpu_pct']:.2f}% cpu, {self_stats['rss_mib']:.0f} MiB"
                     + ("  -  " if A else "  ·  "), "label"))
    foot.append(("fdinfo: all processes (root)" if d["root"] else
                 f"fdinfo: own processes only ({d['procs_unreadable']} others need root)",
                 "label"))
    pt = snap.get("procs")
    start = 0
    if state is not None and height is not None:
        state["frames"] = state.get("frames", 0) + 1
        if state.get("key") == (width, height) and state["frames"] % 10:
            start = state.get("level", 0)
    level = start
    for level in range(start, len(LEVELS)):
        opts = dict(LEVELS[level])
        if not show_cores:
            opts["cores"] = False
        body = _body(snap, width, B, opts, history, A)
        if height is None or pt is None:
            break
        room = height - 1 - len(body) - 1 - footer_extra - 4
        if room >= MIN_PROC_ROWS:
            break
    if state is not None and height is not None:
        state["level"], state["key"] = level, (width, height)
    lines = [_merge(ln) for ln in [fit(header, width)] + body]
    if pt is not None:
        if height is not None:
            rows = height - len(lines) - 1 - footer_extra - 4
        else:
            rows = proc_rows
        if rows > 0:
            # The table only changes when it is swept (every few seconds); the
            # collector then hands over a new object, so identity is the key.
            key = (id(pt), rows, width, d["root"], A)
            if state is not None and state.get("pt_key") == key and state.get("pt_obj") is pt:
                lines += state["pt_lines"]
            else:
                pl = [_merge(ln) for ln in _procs_lines(pt, rows, width, B, d["root"], A)]
                if state is not None:
                    state.update(pt_key=key, pt_obj=pt, pt_lines=pl)
                lines += pl
    lines.append(_merge(fit(foot, width)))
    return lines


def _merge(segs):
    """Join neighbouring segments of the same style (fewer curses calls)."""
    out = []
    for t, st in segs:
        if not t:
            continue
        if out and out[-1][1] == st:
            out[-1] = (out[-1][0] + t, st)
        else:
            out.append((t, st))
    return out


SPARKS = " ▁▂▃▄▅▆▇█"
SPARKS_ASCII = " .:-=+*#%"


def sparkline(values, width, hi=100.0, ascii_only=False):
    chars = SPARKS_ASCII if ascii_only else SPARKS
    vals = list(values)[-width:]
    out = []
    for v in vals:
        if v is None:
            out.append(" ")
        else:
            out.append(chars[max(0, min(8, int(round(8 * v / hi)))) if hi > 0 else 0])
    return "".join(out).rjust(width)


class History:
    """Recent values for the HIST sparklines (kept by the UI, not the snapshot)."""

    def __init__(self, n=120):
        from collections import deque
        self.vals = {k: deque(maxlen=n) for k in ("cpu", "gpu", "ane", "power")}
        self.last = {}
        self.n = 0
        self.power_label = None

    def add(self, snap):
        if snap["interval_s"] is None:
            return
        cpu = snap["cpu"]["util"]
        gpu = snap["gpu"]["busy_pct"]
        ane = [d["busy_pct"] for d in snap["ane"]["devices"] if d["busy_pct"] is not None]
        pw = [s for s in snap["sensors"] if s["kind"] == "power" and s["label"]]
        power = None
        if pw:
            # the first labelled SMC power sensor (Total System Power on M1 machines)
            p = pw[0]
            self.power_label = p["label"]
            power = p["value"]
        for k, v in (("cpu", cpu), ("gpu", gpu), ("ane", max(ane) if ane else None),
                     ("power", power)):
            self.vals[k].append(v)
            self.last[k] = v
        self.n += 1

def fmt_rate(v):
    if v is None:
        return "-"
    for unit, div in (("GB/s", 1e9), ("MB/s", 1e6), ("kB/s", 1e3)):
        if v >= div:
            return f"{v / div:.1f} {unit}"
    return f"{v:.0f} B/s"


def _client_mem(c):
    m = c.get("memory") or {}
    for k in ("resident-", "total-", "memory-"):
        vals = [v for kk, v in m.items() if kk.startswith(k)]
        if vals:
            return sum(vals)
    return None


def _tlabel(s):
    lab = _short_label(s["label"], "temp")
    if lab.lower() in ("temp", "temperature"):
        return s["chip"]          # e.g. macsmc_battery's only sensor
    if s["chip"] != "macsmc_hwmon":
        lab = f"{s['chip']} {lab}"
    return lab


def lines_to_text(lines, width):
    return "\n".join("".join(t for t, _ in segs)[:width].rstrip() for segs in lines)


# --------------------------------------------------------------------------
# Self accounting
# --------------------------------------------------------------------------

class SelfStats:
    def __init__(self):
        self.t0 = time.monotonic()
        self.c0 = self._cpu()
        self.last = (self.t0, self.c0)

    @staticmethod
    def _cpu():
        t = os.times()
        return t.user + t.system

    def interval(self):
        now, c = time.monotonic(), self._cpu()
        lt, lc = self.last
        self.last = (now, c)
        return {"cpu_pct": 100.0 * (c - lc) / (now - lt) if now > lt else 0.0,
                "rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0}

    def total(self):
        now, c = time.monotonic(), self._cpu()
        return {"wall_s": now - self.t0, "cpu_s": c - self.c0,
                "cpu_pct": 100.0 * (c - self.c0) / (now - self.t0) if now > self.t0 else 0.0,
                "maxrss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0}


# --------------------------------------------------------------------------
# Curses UI
# --------------------------------------------------------------------------

STYLES = {}

# Style -> (colour name or None, attributes). Only the eight basic colours are
# used, so 8-colour terminals look the same as 256-colour ones.
STYLE_SPEC = {
    None: (None, ()),
    "label": (None, ("dim",)),          # field names, units
    "dim": (None, ("dim",)),            # idle or missing values
    "value": (None, ("bold",)),         # numbers worth reading
    "good": ("green", ()),
    "warn": ("yellow", ("bold",)),
    "bad": ("red", ("bold",)),
    "head": ("cyan", ("bold",)),        # cluster names, sorted column
    "ptitle": ("cyan", ("bold",)),      # panel titles
    "title": ("cyan", ("bold",)),
    "border": ("blue", ()),
    "active": ("green", ("bold",)),     # busy ANE/GPU panel
}
# Without colour (NO_COLOR, monochrome terminals): meaning through attributes.
STYLE_MONO = {"good": (), "warn": ("bold",), "bad": ("bold", "reverse"), "border": ("dim",),
              "active": ("bold",)}


def use_color():
    """False when NO_COLOR is set (https://no-color.org)."""
    return not os.environ.get("NO_COLOR")


def _init_styles(color):
    attr = {"bold": curses.A_BOLD, "dim": curses.A_DIM, "reverse": curses.A_REVERSE}
    pairs = {}
    if color:
        curses.start_color()
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK
        for i, name in enumerate(("green", "yellow", "red", "cyan", "blue"), start=1):
            try:
                curses.init_pair(i, getattr(curses, "COLOR_" + name.upper()), bg)
                pairs[name] = curses.color_pair(i)
            except curses.error:
                pairs[name] = 0
    for style, (col, attrs) in STYLE_SPEC.items():
        if not color:
            attrs = STYLE_MONO.get(style, attrs)
            col = None
        v = pairs.get(col, 0) if col else 0
        for a in attrs:
            v |= attr[a]
        STYLES[style] = v


ANSI_COLOR = {"green": 32, "yellow": 33, "red": 31, "cyan": 36, "blue": 34}
ANSI_ATTR = {"bold": 1, "dim": 2, "reverse": 7}


def lines_to_ansi(lines, width, color=True):
    """The same lines with ANSI SGR escapes (for --color and captures)."""
    out = []
    for segs in lines:
        s, n = [], 0
        for t, st in segs:
            if n >= width:
                break
            t = t[:width - n]
            n += len(t)
            col, attrs = STYLE_SPEC.get(st, (None, ()))
            if not color:
                attrs = STYLE_MONO.get(st, attrs)
                col = None
            codes = [ANSI_ATTR[a] for a in attrs] + ([ANSI_COLOR[col]] if col else [])
            s.append(f"\x1b[{';'.join(map(str, codes))}m{t}\x1b[0m" if codes else t)
        out.append("".join(s).rstrip())
    return "\n".join(out)


def run_curses(args, collector, hostname):
    def main(stdscr):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        _init_styles(curses.has_colors() and use_color())
        stdscr.timeout(100)
        interval = args.interval
        selfst = SelfStats()
        history = History()
        collector.proc_limit = max(10, stdscr.getmaxyx()[0])
        snap = collector.collect()
        deadline = time.monotonic() + args.duration if args.duration else None
        next_t = time.monotonic() + min(0.25, interval)
        ui = {"cores": not args.no_cores, "interval": interval, "self": None}
        sort_keys = {ord("c"): "cpu", ord("m"): "mem", ord("g"): "gpu", ord("a"): "ane",
                     ord("p"): "pid"}
        while True:
            now = time.monotonic()
            if deadline and now >= deadline:
                return selfst.total()
            if now >= next_t:
                snap = collector.collect()
                history.add(snap)
                next_t = now + interval
                ui["self"] = selfst.interval()
                draw(stdscr, snap, args, hostname, ui, history)
            ch = stdscr.getch()
            if ch in (ord("q"), ord("Q"), 27):
                return selfst.total()
            if ch in (ord("+"), ord("=")):
                interval = min(10.0, interval + 0.5)
            elif ch in (ord("-"), ord("_")):
                interval = max(0.5, interval - 0.5)
            elif ch in (ord("k"), ord("K")):
                ui["cores"] = not ui["cores"]
            elif ch in sort_keys and collector.prev is not None:
                # Re-sort what is on screen now instead of waiting a refresh.
                collector.proc_sort = sort_keys[ch]
                snap["procs"] = derive_procs(collector.prev.get("procs"), snap["drm"]["clients"],
                                             collector.proc_sort, collector.proc_limit,
                                             snap["gpu"]["drivers"])
            elif ch == curses.KEY_RESIZE:
                collector.proc_limit = max(10, stdscr.getmaxyx()[0])
            ui["interval"] = interval
            if ch != -1:
                draw(stdscr, snap, args, hostname, ui, history)
            # Sleep until the next refresh, the deadline or a key press.
            wake = next_t if not deadline else min(next_t, deadline)
            stdscr.timeout(int(max(10, (wake - time.monotonic()) * 1000)))

    return curses.wrapper(main)


def draw(stdscr, snap, args, hostname, ui, history):
    h, w = stdscr.getmaxyx()
    lines = render(snap, width=w, ascii_only=args.ascii, hostname=hostname,
                   show_cores=ui["cores"], self_stats=ui["self"], history=history,
                   height=h, footer_extra=1, state=ui.setdefault("layout", {}))
    keys = [("q", "quit"), ("+/-", f"interval {ui['interval']:.1f}s"), ("c", "cpu"),
            ("m", "mem"), ("g", "gpu"), ("a", "ane"), ("p", "pid"), ("k", "cores")]
    segs = []
    for k, what in keys:
        segs += [(k, "head"), (" " + what + "   ", "label")]
    lines.append(fit(segs, w))
    lines = lines[:h]
    # Only lines that differ from the last frame are rewritten.
    prev = ui.get("frame")
    if prev is None or ui.get("size") != (h, w):
        stdscr.erase()
        prev = []
    for y, segs in enumerate(lines):
        old = prev[y] if y < len(prev) else None
        if old is segs or old == segs:
            continue
        lo, hi = 0, len(segs)
        x = 0
        if old is not None and seg_len(old) == seg_len(segs):
            # Same width: rewrite only the segments between the common
            # beginning and end (in two-column rows often one side only).
            n = min(len(old), len(segs))
            while lo < n and old[lo] == segs[lo]:
                x += len(segs[lo][0])
                lo += 1
            k = 0
            while k < n - lo and old[-1 - k] == segs[-1 - k]:
                k += 1
            hi = len(segs) - k
        else:
            try:
                stdscr.move(y, 0)
                stdscr.clrtoeol()
            except curses.error:
                pass
        for text, style in segs[lo:hi]:
            if x >= w:
                break
            # The bottom-right cell raises curses.error after writing; ignored.
            t = text[:w - x]
            try:
                stdscr.addstr(y, x, t, STYLES.get(style, 0))
            except curses.error:
                pass
            x += len(t)
    for y in range(len(lines), min(len(prev), h)):
        try:
            stdscr.move(y, 0)
            stdscr.clrtoeol()
        except curses.error:
            pass
    ui["frame"], ui["size"] = lines, (h, w)
    stdscr.refresh()


# --------------------------------------------------------------------------
# Fixture recording
# --------------------------------------------------------------------------

def record(out, interval, scan_interval):
    """Record two samples into out/sample0 and out/sample1 for tests."""
    if os.path.exists(out) and os.listdir(out):
        sys.exit(f"astop: {out} exists and is not empty")
    os.makedirs(out, exist_ok=True)
    # Only the date: a wall-clock time next to monotonic timestamps would give
    # away the machine's boot time.
    meta = {"interval_s": interval, "recorded": time.strftime("%Y-%m-%d", time.gmtime()),
            "version": VERSION, "root": os.geteuid() == 0}
    scrubber = Scrubber()
    t = []
    for i in range(2):
        src = RecordingSource(os.path.join(out, f"sample{i}"), scrubber=scrubber)
        # No process table: it would record every process's name.
        col = Collector(src, scan_interval=scan_interval, procs=False)
        col.discover()
        raw = col.sample(full_scan=True)
        t.append(raw["t_ns"])
        if i == 0:
            time.sleep(interval)
    # Monotonic time is time since boot; keep only the interval.
    meta["t0_ns"] = 10 ** 12
    meta["t1_ns"] = 10 ** 12 + (t[1] - t[0])
    with open(os.path.join(out, "meta.json"), "w") as f:
        json.dump(meta, f, indent=1, sort_keys=True)
        f.write("\n")
    print(f"astop: recorded {out} (sample0, sample1, meta.json)")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        prog="astop", description="Terminal dashboard for Apple Silicon Linux hosts "
        "(CPU clusters, ANE, GPU, SMC power, memory, PSI).")
    ap.add_argument("-i", "--interval", type=float, default=1.0,
                    help="refresh interval in seconds (default 1.0)")
    ap.add_argument("--once", action="store_true",
                    help="take two samples one interval apart, print the result and exit")
    ap.add_argument("--json", action="store_true",
                    help="print snapshots as JSON (one object per line); with --once, one object")
    ap.add_argument("-n", "--count", type=int, default=None,
                    help="headless: print this many snapshots and exit (text, or JSON with --json)")
    ap.add_argument("--duration", type=float, default=None,
                    help="exit after this many seconds (interactive or headless)")
    ap.add_argument("--scan-interval", type=float, default=20.0,
                    help="seconds between rescans of running processes for DRM clients; "
                    "new processes are checked within a few seconds (default 20)")
    ap.add_argument("-s", "--sort", choices=PROC_SORTS, default="cpu",
                    help="process table order (default cpu)")
    ap.add_argument("-p", "--procs", type=int, default=None, metavar="N",
                    help="process rows for --once/--count text (default 10) and --json (default 20)")
    ap.add_argument("--proc-interval", type=float, default=5.0,
                    help="seconds between sweeps of the process table (default 5)")
    ap.add_argument("--no-procs", action="store_true",
                    help="no process table (lowest overhead)")
    ap.add_argument("--ascii", action="store_true", help="ASCII bars only")
    ap.add_argument("--no-cores", action="store_true", help="hide per-core bars")
    ap.add_argument("--no-hostname", action="store_true", help="omit the host name")
    ap.add_argument("--width", type=int, default=None, help="text width for --once/--count")
    ap.add_argument("--height", type=int, default=None,
                    help="text height for --once/--count: lay out panels and the process "
                    "table for a terminal this tall (default: show --procs rows)")
    ap.add_argument("--color", action="store_true",
                    help="--once/--count text with ANSI colours (attributes only if NO_COLOR "
                    "is set)")
    ap.add_argument("--root", default="/", help=argparse.SUPPRESS)  # fixture tree (tests)
    ap.add_argument("--record", metavar="DIR",
                    help="record the files read for two samples into DIR (test fixtures); "
                    "process names become process-one, ..., and boot time, device "
                    "identifiers and other names are scrubbed")
    ap.add_argument("--self-stats", action="store_true",
                    help="print the tool's own CPU time and max RSS to stderr on exit")
    ap.add_argument("--version", action="version", version=f"astop {VERSION}")
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.record:
        record(args.record, args.interval, args.scan_interval)
        return 0
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    # Box drawing, blocks and sparklines need UTF-8; anything else gets ASCII.
    enc = (getattr(sys.stdout, "encoding", None) or "").lower()
    if "utf" not in enc or "utf" not in (locale.getpreferredencoding(False) or "").lower():
        args.ascii = True
    hostname = None if args.no_hostname else os.uname().nodename
    col = Collector(Source(args.root), scan_interval=args.scan_interval,
                    proc_interval=args.proc_interval, procs=not args.no_procs)
    col.proc_sort = args.sort
    col.proc_limit = args.procs if args.procs is not None else (20 if args.json else 10)
    if args.height and not args.json:
        col.proc_limit = max(col.proc_limit, args.height)
    selfst = SelfStats()
    history = History()
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)

    headless = args.once or args.json or args.count is not None or not sys.stdout.isatty()
    if not headless:
        total = run_curses(args, col, hostname)
        if args.self_stats and total:
            _print_self(total)
        return 0

    width = args.width or shutil.get_terminal_size((100, 40)).columns
    count = 1 if args.once else args.count
    deadline = time.monotonic() + args.duration if args.duration else None
    col.collect(full_scan=True)
    n = 0
    next_t = time.monotonic() + args.interval
    while True:
        time.sleep(max(0.0, next_t - time.monotonic()))
        next_t += args.interval
        snap = col.collect(full_scan=True if args.once else None)
        st = selfst.interval()
        if args.json:
            snap["self"] = st
            if hostname:
                snap["host"]["hostname"] = hostname
            print(json.dumps(snap, sort_keys=True), flush=True)
        else:
            history.add(snap)
            lines = render(snap, width=width, ascii_only=args.ascii, hostname=hostname,
                           show_cores=not args.no_cores, self_stats=st,
                           history=history if count != 1 else None,
                           height=args.height, proc_rows=col.proc_limit)
            if args.color:
                print(lines_to_ansi(lines, width, use_color()), flush=True)
            else:
                print(lines_to_text(lines, width), flush=True)
            if count != 1:
                print(flush=True)
        n += 1
        if (count is not None and n >= count) or (deadline and time.monotonic() >= deadline):
            break
    if args.self_stats:
        _print_self(selfst.total())
    return 0


def _print_self(t):
    print(f"astop: {t['wall_s']:.1f} s wall, {t['cpu_s']:.3f} s cpu = {t['cpu_pct']:.2f}% "
          f"of one core, max RSS {t['maxrss_mib']:.1f} MiB", file=sys.stderr)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
