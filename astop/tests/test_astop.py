# SPDX-License-Identifier: GPL-2.0-only
"""Tests for astop: parsers, recorded host fixtures and synthetic trees.

Run from the repository root:  python3 -m unittest discover -s tests -v
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, REPO)

import astop  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures")


def fixture_dirs():
    if not os.path.isdir(FIXTURES):
        return []
    return sorted(d for d in os.listdir(FIXTURES)
                  if os.path.isfile(os.path.join(FIXTURES, d, "meta.json")))


def snapshot_from_fixture(name):
    """Derive a snapshot from a recorded fixture's sample0 -> sample1."""
    base = os.path.join(FIXTURES, name)
    with open(os.path.join(base, "meta.json")) as f:
        meta = json.load(f)
    c0 = astop.Collector(astop.Source(os.path.join(base, "sample0")))
    r0 = c0.sample(now_ns=meta["t0_ns"], full_scan=True)
    c1 = astop.Collector(astop.Source(os.path.join(base, "sample1")))
    r1 = c1.sample(now_ns=meta["t1_ns"], full_scan=True)
    return astop.derive(c1.static, r0, r1), r0, r1, meta


class Tree:
    """Builds a fake / for synthetic tests."""

    def __init__(self, root):
        self.root = root

    def w(self, path, text):
        p = os.path.join(self.root, path.lstrip("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def link(self, path, target):
        p = os.path.join(self.root, path.lstrip("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.lexists(p):
            os.unlink(p)
        os.symlink(target, p)

    def mkdir(self, path):
        os.makedirs(os.path.join(self.root, path.lstrip("/")), exist_ok=True)

    def rm(self, path):
        os.unlink(os.path.join(self.root, path.lstrip("/")))


def minimal_host(t, busy=(100, 200), total=(1000, 1000), ncpu=2):
    """/proc and a bare /sys: no cpufreq, no hwmon, no DRM, no ANE."""
    lines = [f"cpu  {busy[0] * ncpu} 0 0 {(total[0] - busy[0]) * ncpu} 0 0 0 0 0 0"]
    for c in range(ncpu):
        lines.append(f"cpu{c} {busy[0]} 0 0 {total[0] - busy[0]} 0 0 0 0 0 0")
    lines.append("intr 0")
    t.w("/proc/stat", "\n".join(lines) + "\n")
    t.w("/proc/loadavg", "0.10 0.20 0.30 1/100 1234\n")
    t.w("/proc/meminfo", "MemTotal:       16000000 kB\nMemFree:         1000000 kB\n"
        "MemAvailable:    4000000 kB\nSwapTotal:       8000000 kB\nSwapFree:        7000000 kB\n")
    t.w("/proc/swaps", "Filename\tType\tSize\tUsed\tPriority\n")
    t.w("/proc/sys/kernel/osrelease", "7.3.7-test\n")
    t.w("/sys/devices/system/cpu/online", f"0-{ncpu - 1}\n")


class ParserTests(unittest.TestCase):
    def test_cpu_list(self):
        self.assertEqual(astop.parse_cpu_list("0-3 6 8-9"), [0, 1, 2, 3, 6, 8, 9])
        self.assertEqual(astop.parse_cpu_list("2,3"), [2, 3])
        self.assertEqual(astop.parse_cpu_list("5"), [5])

    def test_proc_stat(self):
        txt = ("cpu  10 0 10 70 10 0 0 0 0 0\n"
               "cpu0 10 0 10 70 10 0 0 0 5 0\n"
               "intr 1 2 3\n")
        r = astop.parse_proc_stat(txt)
        # busy = total - idle - iowait; guest is not counted twice
        self.assertEqual(r["all"], (20, 100))
        self.assertEqual(r[0], (20, 100))

    def test_psi(self):
        txt = ("some avg10=1.50 avg60=0.20 avg300=0.00 total=12345\n"
               "full avg10=0.10 avg60=0.00 avg300=0.00 total=99\n")
        r = astop.parse_psi(txt)
        self.assertEqual(r["some"]["avg10"], 1.5)
        self.assertEqual(r["full"]["total"], 99)

    def test_meminfo(self):
        r = astop.parse_meminfo("MemTotal:  100 kB\nHugePages_Total:  3\n")
        self.assertEqual(r["MemTotal"], 102400)
        self.assertEqual(r["HugePages_Total"], 3)

    def test_ane_stats(self):
        r = astop.parse_kv_lines("busy_ns 2075493737502\njobs 285810\n")
        self.assertEqual(r, {"busy_ns": 2075493737502, "jobs": 285810})

    def test_time_in_state(self):
        r = astop.parse_time_in_state("600000 100\n2064000 50\n")
        self.assertEqual(r, {600000: 100, 2064000: 50})

    def test_fdinfo_none_without_drm_keys(self):
        self.assertIsNone(astop.parse_fdinfo("pos:\t0\nflags:\t02400002\nmnt_id:\t16\nino:\t449\n"))
        self.assertIsNone(astop.parse_fdinfo(None))

    def test_fdinfo_full(self):
        txt = ("pos:\t0\nflags:\t02400002\n"
               "drm-driver:\tasahi\n"
               "drm-client-id:\t31\n"
               "drm-pdev:\t0000:00:00.0\n"
               "drm-engine-render:\t123456789 ns\n"
               "drm-engine-compute:\t5 ns\n"
               "drm-engine-capacity-render:\t2\n"
               "drm-cycles-render:\t1000\n"
               "drm-maxfreq-render:\t1398000000 Hz\n"
               "drm-total-system:\t12 KiB\n"
               "drm-resident-system:\t3 MiB\n"
               "drm-shared-system:\t0\n"
               "drm-memory-vram:\t1 GiB\n")
        c = astop.parse_fdinfo(txt)
        self.assertEqual(c["driver"], "asahi")
        self.assertEqual(c["client_id"], 31)
        self.assertEqual(c["engines"], {"render": 123456789, "compute": 5})
        self.assertEqual(c["capacity"], {"render": 2})
        self.assertEqual(c["cycles"], {"render": 1000})
        self.assertEqual(c["maxfreq"], {"render": 1398000000})
        self.assertEqual(c["memory"]["total-system"], 12 * 1024)
        self.assertEqual(c["memory"]["resident-system"], 3 * 1024 * 1024)
        self.assertEqual(c["memory"]["shared-system"], 0)
        self.assertEqual(c["memory"]["memory-vram"], 1024 ** 3)

    def test_fdinfo_ane_keys(self):
        # The keys the ANE driver (issue #1) will expose.
        c = astop.parse_fdinfo("drm-driver:\tane\ndrm-client-id:\t7\n"
                               "drm-engine-ane:\t42 ns\ndrm-resident-memory:\t8 KiB\n")
        self.assertEqual(c["driver"], "ane")
        self.assertEqual(c["engines"], {"ane": 42})
        self.assertEqual(c["memory"], {"resident-memory": 8192})

    def test_bar(self):
        self.assertEqual(astop.bar(0, 4), "    ")
        self.assertEqual(astop.bar(100, 4), "████")
        self.assertEqual(astop.bar(50, 4), "██  ")
        self.assertEqual(astop.bar(None, 3, ascii_only=True), "...")
        self.assertEqual(astop.bar(50, 4, ascii_only=True), "##..")
        self.assertEqual(len(astop.bar(37.3, 10)), 10)


class RecordedFixtureTests(unittest.TestCase):
    """Every fixture under tests/fixtures derives and renders."""

    def test_all_fixtures_render(self):
        names = fixture_dirs()
        self.assertTrue(names, "no recorded fixtures")
        for name in names:
            with self.subTest(fixture=name):
                snap, r0, r1, meta = snapshot_from_fixture(name)
                json.dumps(snap)
                self.assertGreater(snap["interval_s"], 0)
                self.assertTrue(snap["cpu"]["clusters"])
                for cl in snap["cpu"]["clusters"]:
                    self.assertIn(cl["type"], ("E", "P", "C"))
                    if cl["util"] is not None:
                        self.assertGreaterEqual(cl["util"], 0)
                        self.assertLessEqual(cl["util"], 100.0001)
                for width in (80, 120):
                    for ascii_only in (False, True):
                        lines = astop.render(snap, width=width, ascii_only=ascii_only)
                        text = astop.lines_to_text(lines, width)
                        self.assertIn("CPU", text)
                        self.assertIn("ANE", text)
                        self.assertIn("GPU", text)
                        self.assertIn("Memory", text)
                        for line in text.splitlines():
                            self.assertLessEqual(len(line), width)

    def _need(self, name):
        if name not in fixture_dirs():
            self.skipTest(f"fixture {name} not recorded")
        return snapshot_from_fixture(name)

    def test_mac_studio_m1_max(self):
        snap, r0, r1, meta = self._need("t6001-j375c-hub")
        names = [c["name"] for c in snap["cpu"]["clusters"]]
        self.assertEqual(names, ["E", "P0", "P1"])
        self.assertEqual(snap["cpu"]["clusters"][0]["cpus"], [0, 1])
        self.assertEqual(snap["ane"]["state"], "absent")
        labels = [s["label"] for s in snap["sensors"] if s["kind"] == "power"]
        self.assertEqual(labels, ["Total System Power", "AC Input Power", "3.8 V Rail Power"])
        self.assertIsNone(snap["battery"])
        self.assertIn(snap["gpu"]["state"], ("not-reported", "no-clients"))
        self.assertEqual(snap["gpu"]["drivers"], ["asahi"])

    def test_m1_pro_laptop_with_ane(self):
        snap, r0, r1, meta = self._need("t6000-j314s-ane")
        self.assertEqual([c["name"] for c in snap["cpu"]["clusters"]], ["E", "P0", "P1"])
        self.assertEqual([len(c["cpus"]) for c in snap["cpu"]["clusters"]], [2, 3, 3])
        ane = snap["ane"]
        self.assertEqual(ane["state"], "active")
        self.assertEqual(len(ane["devices"]), 1)
        d = ane["devices"][0]
        s0 = r0["ane"][0]["stats"]
        s1 = r1["ane"][0]["stats"]
        dt = meta["t1_ns"] - meta["t0_ns"]
        self.assertAlmostEqual(d["busy_pct"], 100.0 * (s1["busy_ns"] - s0["busy_ns"]) / dt, 6)
        self.assertAlmostEqual(d["jobs_per_s"], (s1["jobs"] - s0["jobs"]) / (dt / 1e9), 6)
        self.assertEqual(d["name"], "npu@285c04000")
        self.assertIsNotNone(snap["battery"])
        power = [s["label"] for s in snap["sensors"] if s["kind"] == "power" and s["label"]]
        self.assertIn("Heatpipe Power", power)

    def test_m1_max_laptop_without_ane(self):
        snap, r0, r1, meta = self._need("t6001-j314c-noane")
        self.assertEqual(snap["ane"]["state"], "absent")
        self.assertEqual([c["name"] for c in snap["cpu"]["clusters"]], ["E", "P0", "P1"])
        self.assertIsNotNone(snap["battery"])


class SyntheticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Tree(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def collect_pair(self, mutate, dt_ns=1_000_000_000):
        c = astop.Collector(astop.Source(self.tmp.name))
        r0 = c.sample(now_ns=10 ** 12, full_scan=True)
        mutate()
        c.static = None   # rediscover, as a fresh process would
        r1 = c.sample(now_ns=10 ** 12 + dt_ns, full_scan=True)
        return astop.derive(c.static, r0, r1)

    def test_minimal_host_without_cpufreq_hwmon_drm(self):
        minimal_host(self.t)
        snap = self.collect_pair(lambda: minimal_host(self.t, busy=(200, 0), total=(1100, 0)))
        self.assertEqual(snap["ane"]["state"], "absent")
        self.assertEqual(snap["gpu"]["state"], "absent")
        self.assertEqual(snap["sensors"], [])
        self.assertEqual(len(snap["cpu"]["clusters"]), 1)
        self.assertAlmostEqual(snap["cpu"]["cores"][0]["util"], 100.0)
        text = astop.lines_to_text(astop.render(snap, width=80), 80)
        self.assertIn("no SMC power sensors", text)
        self.assertIn("no GPU render node", text)
        self.assertIn("no Neural Engine", text)

    def test_cpu_util_and_freq_average(self):
        minimal_host(self.t, ncpu=4)
        base = "/sys/devices/system/cpu"
        for c, cap in enumerate((400, 400, 1024, 1024)):
            self.t.w(f"{base}/cpu{c}/cpu_capacity", f"{cap}\n")
        for pol, cpus, mx in (("policy0", "0 1", 2064000), ("policy2", "2 3", 3228000)):
            p = f"{base}/cpufreq/{pol}"
            self.t.w(p + "/related_cpus", cpus + "\n")
            self.t.w(p + "/cpuinfo_min_freq", "600000\n")
            self.t.w(p + "/cpuinfo_max_freq", f"{mx}\n")
            self.t.w(p + "/scaling_cur_freq", "600000\n")
            self.t.w(p + "/stats/time_in_state", "600000 100\n2000000 0\n")

        def mutate():
            minimal_host(self.t, busy=(150, 0), total=(1100, 0), ncpu=4)
            # 50 ticks at 600 MHz, 50 at 2000 MHz -> average 1300 MHz
            self.t.w(base + "/cpufreq/policy0/stats/time_in_state", "600000 150\n2000000 50\n")
            self.t.w(base + "/cpufreq/policy0/scaling_cur_freq", "2000000\n")
        snap = self.collect_pair(mutate)
        cl = snap["cpu"]["clusters"]
        self.assertEqual([c["name"] for c in cl], ["E", "P"])
        self.assertAlmostEqual(cl[0]["freq_avg_mhz"], 1300.0)
        self.assertEqual(cl[0]["freq_mhz"], 2000.0)
        self.assertAlmostEqual(cl[0]["util"], 50.0)
        self.assertIsNone(cl[1]["freq_avg_mhz"])   # no time passed in any state

    def test_ane_states(self):
        minimal_host(self.t)
        dt = "/proc/device-tree/soc/npu@285c04000"
        self.t.w(dt + "/compatible", "apple,t6000-ane\0apple,ane\0")
        c = astop.Collector(astop.Source(self.tmp.name))
        self.assertEqual(c.discover()["ane"]["state"], "driver-not-loaded")
        self.t.mkdir("/sys/bus/platform/devices/285c04000.npu/driver")
        self.assertEqual(c.discover()["ane"]["state"], "no-stats")
        self.t.w(dt + "/status", "disabled\0")
        self.assertEqual(c.discover()["ane"]["state"], "disabled")

    def _ane_dt(self):
        self.t.w("/proc/device-tree/soc/npu@285c04000/compatible", "apple,t6000-ane\0")
        return "/sys/bus/platform/devices/285c04000.npu"

    def test_ane_counters(self):
        minimal_host(self.t)
        dev = self._ane_dt()
        self.t.w(dev + "/ane_stats", "busy_ns 1000000000\njobs 100\n")
        self.t.w(dev + "/power/runtime_status", "active\n")
        self.t.w(dev + "/wedged", "0\n")
        snap = self.collect_pair(
            lambda: self.t.w(dev + "/ane_stats", "busy_ns 1250000000\njobs 230\n"),
            dt_ns=500_000_000)
        d = snap["ane"]["devices"][0]
        self.assertEqual(snap["ane"]["state"], "active")
        self.assertAlmostEqual(d["busy_pct"], 50.0)
        self.assertAlmostEqual(d["jobs_per_s"], 260.0)
        self.assertEqual(d["runtime_status"], "active")
        self.assertEqual(d["wedged"], 0)

    def test_ane_counter_reset_gives_no_rate(self):
        minimal_host(self.t)
        dev = self._ane_dt()
        self.t.w(dev + "/ane_stats", "busy_ns 1000\njobs 100\n")
        snap = self.collect_pair(lambda: self.t.w(dev + "/ane_stats", "busy_ns 10\njobs 1\n"))
        d = snap["ane"]["devices"][0]
        self.assertIsNone(d["busy_pct"])
        self.assertIsNone(d["jobs_per_s"])

    def _drm_host(self):
        minimal_host(self.t)
        self.t.w("/sys/class/drm/renderD128/device/uevent", "DRIVER=asahi\nOF_NAME=gpu\n")
        self.t.w("/sys/class/drm/card1/device/uevent", "DRIVER=asahi\n")
        self.t.w("/sys/class/accel/accel0/device/uevent", "DRIVER=ane\nOF_NAME=npu\n")

    def _client(self, pid, fd, dev, text, comm="python"):
        self.t.link(f"/proc/{pid}/fd/{fd}", dev)
        self.t.w(f"/proc/{pid}/fdinfo/{fd}", "pos:\t0\nflags:\t02400002\n" + text)
        self.t.w(f"/proc/{pid}/comm", comm + "\n")

    def test_gpu_not_reported_by_driver(self):
        self._drm_host()
        # 7.3.7 asahi: drm-driver and drm-client-id only
        self._client(100, 5, "/dev/dri/renderD128", "drm-driver:\tasahi\ndrm-client-id:\t31\n")
        # 7.1/7.3.4 asahi: no drm-* keys at all
        self._client(101, 3, "/dev/dri/renderD128", "")
        snap = self.collect_pair(lambda: None)
        self.assertEqual(snap["gpu"]["state"], "not-reported")
        self.assertEqual(len(snap["gpu"]["clients"]), 2)
        text = astop.lines_to_text(astop.render(snap, width=100), 100)
        self.assertIn("not reported by driver", text)

    def test_gpu_and_ane_fdinfo_generic(self):
        self._drm_host()
        gpu = ("drm-driver:\tasahi\ndrm-client-id:\t40\n"
               "drm-engine-render:\t{r} ns\ndrm-engine-compute:\t{c} ns\n"
               "drm-engine-capacity-compute:\t2\n"
               "drm-resident-system:\t2 MiB\n")
        ane = "drm-driver:\tane\ndrm-client-id:\t{i}\ndrm-engine-ane:\t{n} ns\n"
        # pid 200 and its child 201 share client 40 (inherited fd): counted once
        self._client(200, 7, "/dev/dri/renderD128", gpu.format(r=0, c=0))
        self._client(201, 7, "/dev/dri/renderD128", gpu.format(r=0, c=0), comm="worker")
        self._client(300, 4, "/dev/accel/accel0", ane.format(i=50, n=10 ** 9))
        self._client(301, 4, "/dev/accel/accel0", ane.format(i=51, n=0))

        def mutate():
            # 1 s later: render busy 0.25 s; compute 1 s on a 2-wide engine = 50%
            for pid in (200, 201):
                self.t.w(f"/proc/{pid}/fdinfo/7",
                         gpu.format(r=250_000_000, c=1_000_000_000))
            self.t.w("/proc/300/fdinfo/4", ane.format(i=50, n=10 ** 9 + 400_000_000))
            self.t.w("/proc/301/fdinfo/4", ane.format(i=51, n=100_000_000))
        snap = self.collect_pair(mutate)
        g = snap["gpu"]
        self.assertEqual(g["state"], "ok")
        self.assertEqual(len(g["clients"]), 1)
        self.assertEqual(g["clients"][0]["pids"], [200, 201])
        self.assertAlmostEqual(g["engines"]["render"], 25.0)
        self.assertAlmostEqual(g["engines"]["compute"], 50.0)
        self.assertEqual(g["clients"][0]["memory"]["resident-system"], 2 * 1024 * 1024)
        a = {c["pid"]: c["engine_util"]["ane"] for c in snap["ane"]["clients"]}
        self.assertAlmostEqual(a[300], 40.0)
        self.assertAlmostEqual(a[301], 10.0)
        text = astop.lines_to_text(astop.render(snap, width=100), 100)
        self.assertRegex(text, r"render .* 25%")

    def test_asahi_fdinfo_keys_two_files_per_process(self):
        # The asahi driver's keys (vertex/fragment/compute, *-memory). Mesa opens
        # two DRM files per process; only one carries work.
        self._drm_host()
        tmpl = ("drm-driver:\tasahi\ndrm-client-id:\t{i}\n"
                "drm-engine-vertex:\t{v} ns\ndrm-engine-fragment:\t{f} ns\n"
                "drm-engine-compute:\t{c} ns\n"
                "drm-total-memory:\t{m} KiB\ndrm-shared-memory:\t0\n"
                "drm-resident-memory:\t{m} KiB\n")
        self._client(600, 5, "/dev/dri/renderD128", tmpl.format(i=70, v=0, f=0, c=0, m=2048))
        self._client(600, 6, "/dev/dri/renderD128", tmpl.format(i=71, v=0, f=0, c=0, m=16))
        self.t.w("/proc/600/stat", pid_stat(600, "vkcube", 0))

        def mutate():
            # 1 s: vertex 0.3 s and fragment 0.6 s overlap in time; compute idle
            self.t.w("/proc/600/fdinfo/5",
                     tmpl.format(i=70, v=300_000_000, f=600_000_000, c=0, m=2048))
        snap = self.collect_pair(mutate)
        g = snap["gpu"]
        self.assertEqual(g["state"], "ok")
        self.assertEqual(len(g["clients"]), 2)          # two client ids, counted once each
        self.assertAlmostEqual(g["engines"]["vertex"], 30.0)
        self.assertAlmostEqual(g["engines"]["fragment"], 60.0)
        self.assertAlmostEqual(g["busy_pct"], 60.0)      # busiest engine, not the sum
        rows = {r["pid"]: r for r in snap["procs"]["rows"]}
        self.assertAlmostEqual(rows[600]["gpu"], 60.0)   # per client busiest, summed per process
        mem = {c["client_id"]: c["memory"] for c in g["clients"]}
        self.assertEqual(mem[70]["resident-memory"], 2048 * 1024)
        self.assertEqual(mem[70]["total-memory"], 2048 * 1024)

    def test_client_reopened_with_new_id_has_no_rate(self):
        self._drm_host()
        self._client(400, 5, "/dev/accel/accel0",
                     "drm-driver:\tane\ndrm-client-id:\t1\ndrm-engine-ane:\t500 ns\n")
        snap = self.collect_pair(lambda: self.t.w(
            "/proc/400/fdinfo/5", "drm-driver:\tane\ndrm-client-id:\t2\ndrm-engine-ane:\t0 ns\n"))
        self.assertEqual(len(snap["ane"]["clients"]), 1)
        self.assertIsNone(snap["ane"]["clients"][0]["engine_util"]["ane"])

    def test_client_closed_between_samples(self):
        self._drm_host()
        self._client(500, 5, "/dev/dri/renderD128",
                     "drm-driver:\tasahi\ndrm-client-id:\t9\ndrm-engine-render:\t1 ns\n")

        def mutate():
            self.t.rm("/proc/500/fdinfo/5")
            self.t.rm("/proc/500/fd/5")
        snap = self.collect_pair(mutate)
        self.assertEqual(snap["gpu"]["clients"], [])
        self.assertEqual(snap["gpu"]["state"], "no-clients")

    def test_hwmon_enumeration_does_not_assume_names(self):
        minimal_host(self.t)
        h = "/sys/class/hwmon/hwmon3"
        self.t.w(h + "/name", "macsmc_hwmon\n")
        self.t.w(h + "/power1_input", "5000000\n")
        self.t.w(h + "/power1_label", "Total System Power\n")
        self.t.w(h + "/power7_input", "1500000\n")
        self.t.w(h + "/power7_label", "Some Future Rail Power\n")
        self.t.w(h + "/temp2_input", "41500\n")
        self.t.w(h + "/temp2_label", "Heatsink\n")
        self.t.w(h + "/fan1_input", "1200\n")
        # an unlabelled sensor on another chip is skipped
        self.t.w("/sys/class/hwmon/hwmon4/name", "tas2764\n")
        self.t.w("/sys/class/hwmon/hwmon4/temp1_input", "30000\n")
        snap = self.collect_pair(lambda: None)
        pw = {s["label"]: s["value"] for s in snap["sensors"] if s["kind"] == "power"}
        self.assertEqual(pw, {"Total System Power": 5.0, "Some Future Rail Power": 1.5})
        self.assertNotIn("tas2764", [s["chip"] for s in snap["sensors"]])
        text = astop.lines_to_text(astop.render(snap, width=100), 100)
        self.assertRegex(text, r"Some Future Rail +1\.50 W")
        self.assertRegex(text, r"Heatsink +41\.5")
        self.assertIn("1200 rpm", text)

    def test_battery(self):
        minimal_host(self.t)
        b = "/sys/class/power_supply/macsmc-battery"
        self.t.w(b + "/type", "Battery\n")
        self.t.w(b + "/capacity", "87\n")
        self.t.w(b + "/status", "Discharging\n")
        self.t.w(b + "/power_now", "12500000\n")
        self.t.w("/sys/class/power_supply/macsmc-ac/type", "Mains\n")
        self.t.w("/sys/class/power_supply/macsmc-ac/online", "0\n")
        snap = self.collect_pair(lambda: None)
        self.assertEqual(snap["battery"]["capacity"], 87)
        self.assertAlmostEqual(snap["battery"]["power_w"], 12.5)
        self.assertEqual(snap["ac_online"], 0)


class ScannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Tree(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_pid_found_at_once_and_reuse_found_on_deep_rescan(self):
        self.t.link("/proc/10/fd/0", "/dev/null")
        s = astop.DrmScanner(astop.Source(self.tmp.name), rescan_interval=10, deep_every=3,
                             list_interval=0)
        s.update(0.0)
        self.assertEqual(s.known(), [])
        # a new process is scanned on the tick after it appears, before any rescan
        self.t.link("/proc/11/fd/3", "/dev/dri/renderD128")
        s.update(1.0)
        self.assertEqual(s.known(), [])
        s.update(2.0)
        self.assertEqual(s.known(), [((11, 3), "/dev/dri/renderD128")])
        # same fd numbers, new target: invisible until a deep rescan
        self.t.link("/proc/10/fd/0", "/dev/accel/accel0")
        s.update(11.0)          # rescan 2: fd set unchanged, skipped
        self.assertNotIn(((10, 0), "/dev/accel/accel0"), s.known())
        s.update(22.0)          # rescan 3: deep
        self.assertIn(((10, 0), "/dev/accel/accel0"), s.known())

    def test_young_process_opening_device_late(self):
        self.t.link("/proc/10/fd/0", "/dev/null")
        s = astop.DrmScanner(astop.Source(self.tmp.name), rescan_interval=10,
                             deep_every=100, young_window=5, list_interval=0)
        s.update(0.0)
        self.t.link("/proc/20/fd/0", "/dev/null")       # worker starts
        s.update(1.0)
        s.update(2.0)
        self.assertEqual(s.known(), [])
        self.t.link("/proc/20/fd/4", "/dev/accel/accel0")  # opens the ANE later
        s.update(3.0)                                     # no rescan due, still found
        self.assertEqual(s.known(), [((20, 4), "/dev/accel/accel0")])
        # an old process doing the same waits for the rescan
        self.t.link("/proc/10/fd/4", "/dev/accel/accel0")
        s.update(4.0)
        self.assertNotIn(((10, 4), "/dev/accel/accel0"), s.known())
        s.update(10.0)
        self.assertIn(((10, 4), "/dev/accel/accel0"), s.known())

    def test_short_lived_process_never_scanned(self):
        s = astop.DrmScanner(astop.Source(self.tmp.name), rescan_interval=10, list_interval=0)
        scanned = []
        real_scan = s._scan
        s._scan = lambda pid, prev: (scanned.append(pid), real_scan(pid, prev))
        self.t.mkdir("/proc/1")
        s.update(0.0)
        self.t.link("/proc/30/fd/0", "/dev/dri/renderD128")
        s.update(1.0)
        self.t.rm("/proc/30/fd/0")
        os.rmdir(os.path.join(self.tmp.name, "proc/30/fd"))
        os.rmdir(os.path.join(self.tmp.name, "proc/30"))
        s.update(2.0)
        self.assertNotIn(30, scanned)
        self.assertNotIn(30, s.pids)

    def test_proc_listed_only_when_fork_counter_moves(self):
        s = astop.DrmScanner(astop.Source(self.tmp.name), rescan_interval=100, list_interval=0)
        self.t.mkdir("/proc/1")
        s.update(0.0, forks="5")
        self.t.link("/proc/40/fd/2", "/dev/dri/renderD128")
        s.update(1.0, forks="5")        # nothing forked: /proc not listed
        s.update(2.0, forks="5")
        self.assertEqual(s.known(), [])
        s.update(3.0, forks="6")        # listed, 40 is new
        s.update(4.0, forks="6")        # scanned on the next tick
        self.assertEqual(s.known(), [((40, 2), "/dev/dri/renderD128")])

    def test_proc_listing_rate_limited(self):
        s = astop.DrmScanner(astop.Source(self.tmp.name), rescan_interval=100, list_interval=2)
        self.t.mkdir("/proc/1")
        s.update(0.0, forks="1")
        self.t.link("/proc/41/fd/2", "/dev/dri/renderD128")
        s.update(1.0, forks="2")        # listing not due yet
        s.update(2.0, forks="3")        # listed
        s.update(3.0, forks="3")        # scanned
        self.assertEqual(s.known(), [((41, 2), "/dev/dri/renderD128")])

    def test_changed_fd_set_rescanned(self):
        self.t.link("/proc/10/fd/0", "/dev/null")
        s = astop.DrmScanner(astop.Source(self.tmp.name), rescan_interval=10, deep_every=100)
        s.update(0.0)
        self.t.link("/proc/10/fd/5", "/dev/accel/accel0")
        s.update(5.0)
        self.assertEqual(s.known(), [])
        s.update(10.0)
        self.assertEqual(s.known(), [((10, 5), "/dev/accel/accel0")])

    def test_exited_pid_dropped(self):
        self.t.link("/proc/12/fd/1", "/dev/dri/renderD128")
        s = astop.DrmScanner(astop.Source(self.tmp.name), list_interval=0)
        s.update(0.0)
        self.assertEqual(len(s.known()), 1)
        self.t.rm("/proc/12/fd/1")
        os.rmdir(os.path.join(self.tmp.name, "proc/12/fd"))
        os.rmdir(os.path.join(self.tmp.name, "proc/12"))
        s.update(1.0)
        self.assertEqual(s.known(), [])


def pid_stat(pid, comm, ticks, rss_pages=100, kthread=False, threads=1):
    """A /proc/<pid>/stat line with utime+stime = ticks."""
    flags = astop.PF_KTHREAD if kthread else 0
    f = ["S", "1", "1", "1", "0", "-1", str(flags), "0", "0", "0", "0",
         str(ticks), "0", "0", "0", "20", "0", str(threads), "0", "100", "1000", str(rss_pages)]
    f += ["0"] * 30
    return f"{pid} ({comm}) " + " ".join(f) + "\n"


class ProcTableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Tree(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_pid_stat_with_spaces_and_parens_in_comm(self):
        p = astop.parse_pid_stat(pid_stat(7, "tmux: server (x)", 250, rss_pages=3, threads=4))
        self.assertEqual(p, ("tmux: server (x)", "S", 250, 4, 3, False))
        self.assertTrue(astop.parse_pid_stat(pid_stat(2, "kthreadd", 0, kthread=True))[5])
        self.assertIsNone(astop.parse_pid_stat("garbage"))

    def test_cpu_percent_and_kernel_threads_swept_less_often(self):
        hz = os.sysconf("SC_CLK_TCK")
        self.t.w("/proc/10/stat", pid_stat(10, "worker", 0))
        self.t.w("/proc/2/stat", pid_stat(2, "kthreadd", 0, kthread=True))
        pt = astop.ProcTable(astop.Source(self.tmp.name), interval=2, full_every=2,
                             kthread_every=4)
        names = ["10", "2", "self"]
        pt.update(0.0, 0, names)                             # sweep 1: everything
        self.t.w("/proc/10/stat", pid_stat(10, "worker", hz))   # 1 s of CPU in 2 s
        pt.update(1.0, 10 ** 9, names)                       # not due
        self.assertFalse(pt.swept)
        pt.update(2.0, 2 * 10 ** 9, names)                   # sweep 2: kthread idle
        self.assertAlmostEqual(pt.rows[10]["cpu"], 50.0)
        self.assertEqual(pt.rows[2]["cpu"], 0.0)
        self.t.w("/proc/2/stat", pid_stat(2, "kthreadd", hz))   # kthread wakes up
        pt.update(4.0, 4 * 10 ** 9, names)                   # sweep 3: full, not kthreads
        self.assertEqual(pt.rows[2]["cpu"], 0.0)
        pt.update(6.0, 6 * 10 ** 9, names)                   # sweep 4: partial
        pt.update(8.0, 8 * 10 ** 9, names)                   # sweep 5: idle kthreads too
        self.assertAlmostEqual(pt.rows[2]["cpu"], 100.0 / 6)  # average since t=2
        self.assertEqual(pt.rows[10]["rss"], 100 * os.sysconf("SC_PAGE_SIZE"))
        pt.update(10.0, 10 * 10 ** 9, ["2"])                  # 10 exited
        self.assertNotIn(10, pt.rows)

    def test_idle_processes_read_only_on_full_sweeps(self):
        hz = os.sysconf("SC_CLK_TCK")
        self.t.w("/proc/20/stat", pid_stat(20, "sleeper", 5))
        pt = astop.ProcTable(astop.Source(self.tmp.name), interval=1, full_every=3)
        pt.update(0.0, 0, ["20"])                            # full
        pt.update(1.0, 10 ** 9, ["20"])                      # read: idle (5 -> 5)
        self.assertEqual(pt.rows[20]["cpu"], 0.0)
        self.t.w("/proc/20/stat", pid_stat(20, "sleeper", 5 + hz))   # wakes up
        pt.update(2.0, 2 * 10 ** 9, ["20"])                  # partial: skipped
        self.assertEqual(pt.rows[20]["cpu"], 0.0)
        pt.update(3.0, 3 * 10 ** 9, ["20"])                  # full: 1 s CPU over 2 s
        self.assertAlmostEqual(pt.rows[20]["cpu"], 50.0)
        self.assertTrue(pt.full)

    def test_merge_sort_and_limit(self):
        rows = {1: {"pid": 1, "comm": "a", "cpu": 5.0, "rss": 10, "user": "u", "kthread": False},
                2: {"pid": 2, "comm": "b", "cpu": 50.0, "rss": 5, "user": "u", "kthread": False},
                3: {"pid": 3, "comm": "c", "cpu": None, "rss": 99, "user": "u", "kthread": False}}
        clients = [
            {"pid": 1, "driver": "asahi", "engine_util": {"render": 30.0, "compute": 10.0}},
            {"pid": 1, "driver": "asahi", "engine_util": {"render": 5.0}},
            {"pid": 3, "driver": "ane", "engine_util": {"ane": 40.0}},
            {"pid": 2, "driver": "asahi", "engine_util": {}},
            {"pid": 2, "driver": "apple-drm", "engine_util": {}},
        ]
        def order(sort, limit=None):
            r = astop.derive_procs(rows, clients, sort, limit, ["asahi"])
            return [x["pid"] for x in r["rows"]], r
        self.assertEqual(order("cpu")[0], [2, 1, 3])
        self.assertEqual(order("mem")[0], [3, 1, 2])
        self.assertEqual(order("gpu")[0], [1, 2, 3])    # 2 has a client without stats
        self.assertEqual(order("ane")[0], [3, 2, 1])
        self.assertEqual(order("pid", 2)[0], [1, 2])
        _, r = order("cpu")
        by = {x["pid"]: x for x in r["rows"]}
        self.assertAlmostEqual(by[1]["gpu"], 35.0)       # busiest engine per client, summed
        self.assertIsNone(by[2]["gpu"])
        self.assertTrue(by[2]["gpu_open"])
        self.assertEqual(by[3]["ane"], 40.0)
        self.assertEqual(r["count"], 3)

    def test_collector_process_table_in_snapshot(self):
        minimal_host(self.t)
        self.t.w("/proc/50/stat", pid_stat(50, "python", 0))
        c = astop.Collector(astop.Source(self.tmp.name))
        c.collect(now_ns=10 ** 12, full_scan=True)
        hz = os.sysconf("SC_CLK_TCK")
        self.t.w("/proc/50/stat", pid_stat(50, "python", hz // 2))
        snap = c.collect(now_ns=10 ** 12 + 10 ** 9, full_scan=True)
        row = snap["procs"]["rows"][0]
        self.assertEqual((row["pid"], row["comm"]), (50, "python"))
        self.assertAlmostEqual(row["cpu"], 100.0 * (hz // 2) / hz)
        text = astop.lines_to_text(astop.render(snap, width=100), 100)
        self.assertIn("Processes", text)
        self.assertIn("python", text)
        json.dumps(snap)


class IoAndHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Tree(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_net_and_disk_rates_physical_only(self):
        minimal_host(self.t)
        self.t.w("/sys/class/net/end0/device/uevent", "DRIVER=atlantic\n")
        self.t.mkdir("/sys/class/net/lo")
        self.t.w("/sys/block/nvme0n1/device/uevent", "DRIVER=nvme\n")
        self.t.mkdir("/sys/block/zram0")
        hdr = "Inter-|   Receive\n face |bytes packets\n"
        def netdev(rx, tx):
            return hdr + (f"    lo: 999 0 0 0 0 0 0 0 999 0 0 0 0 0 0 0\n"
                          f"  end0: {rx} 0 0 0 0 0 0 0 {tx} 0 0 0 0 0 0 0\n")
        def disk(r, w):
            return (f" 259 0 nvme0n1 0 0 {r} 0 0 0 {w} 0 0 0 0\n"
                    f" 251 0 zram0 0 0 777 0 0 0 777 0 0 0 0\n")
        self.t.w("/proc/net/dev", netdev(1000, 2000))
        self.t.w("/proc/diskstats", disk(0, 0))
        c = astop.Collector(astop.Source(self.tmp.name), procs=False)
        c.collect(now_ns=0, full_scan=True)
        self.t.w("/proc/net/dev", netdev(3000, 2500))
        self.t.w("/proc/diskstats", disk(4, 8))
        snap = c.collect(now_ns=2 * 10 ** 9, full_scan=True)
        self.assertEqual(list(snap["net"]["ifaces"]), ["end0"])
        self.assertAlmostEqual(snap["net"]["rx_bps"], 1000.0)
        self.assertAlmostEqual(snap["net"]["tx_bps"], 250.0)
        self.assertEqual(list(snap["disk"]["disks"]), ["nvme0n1"])
        self.assertAlmostEqual(snap["disk"]["read_bps"], 4 * 512 / 2)
        self.assertAlmostEqual(snap["disk"]["write_bps"], 8 * 512 / 2)
        self.assertIsNone(snap["procs"])
        text = astop.lines_to_text(astop.render(snap, width=100), 100)
        self.assertRegex(text, r"net +rx +1\.0 kB/s")
        self.assertNotIn("Processes", text)

    def test_sparkline(self):
        self.assertEqual(astop.sparkline([0, 50, 100, None], 4), " ▄█ ")
        self.assertEqual(astop.sparkline([100], 3), "  █")
        self.assertEqual(astop.sparkline([0, 100], 2, ascii_only=True), " %")


class LayoutTests(unittest.TestCase):
    """The panel layout at typical terminal sizes, on every recorded fixture."""

    SIZES = ((80, 24), (120, 40), (200, 60))

    def snap(self, name):
        snap, *_ = snapshot_from_fixture(name)
        snap["procs"] = astop.derive_procs(
            {i: {"pid": i, "comm": f"process-{i}", "cpu": float(i), "rss": 4096 * i,
                 "user": "user", "kthread": False} for i in range(1, 80)}, [], "cpu", None)
        h = astop.History()
        for _ in range(30):
            h.add(snap)
        return snap, h

    def render(self, snap, h, w, rows, ascii_only=False):
        lines = astop.render(snap, width=w, history=h, height=rows, footer_extra=1,
                             ascii_only=ascii_only)
        return lines, astop.lines_to_text(lines, w)

    def test_sizes(self):
        names = fixture_dirs()
        self.assertTrue(names)
        for name in names:
            snap, h = self.snap(name)
            for w, rows in self.SIZES:
                with self.subTest(fixture=name, size=f"{w}x{rows}"):
                    lines, text = self.render(snap, h, w, rows)
                    # fits: every line exactly the width, one line left for the key line
                    self.assertLessEqual(len(lines), rows - 1)
                    for ln in lines:
                        self.assertEqual(astop.seg_len(ln), w)
                    for title in ("CPU", "Power", "Processes"):
                        self.assertIn(title, text)
                    self.assertTrue("ANE" in text and "GPU" in text)
                    # the process table has rows, highest CPU first
                    self.assertIn("process-79", text)
                    shown = sum(1 for ln in text.splitlines() if "process-" in ln)
                    self.assertGreaterEqual(shown, astop.MIN_PROC_ROWS)
                    two = any(ln.count("╭") == 2 for ln in text.splitlines())
                    self.assertEqual(two, w >= astop.TWO_COLUMNS)
                    if (w, rows) == (200, 60):
                        for title in ("Memory", "Sensors", "Network / Disk", "hist"):
                            self.assertIn(title, text)
                    if (w, rows) == (80, 24):
                        self.assertNotIn("Sensors", text)     # condensed first

    def test_taller_terminal_shows_more_processes(self):
        snap, h = self.snap(fixture_dirs()[0])
        count = lambda t: sum(1 for ln in t.splitlines() if "process-" in ln)  # noqa: E731
        self.assertGreater(count(self.render(snap, h, 120, 60)[1]),
                           count(self.render(snap, h, 120, 40)[1]))

    def test_ascii(self):
        snap, h = self.snap(fixture_dirs()[0])
        for w, rows in self.SIZES:
            _, text = self.render(snap, h, w, rows, ascii_only=True)
            text.encode("ascii")

    def test_ansi_and_no_color(self):
        snap, h = self.snap(fixture_dirs()[0])
        lines, _ = self.render(snap, h, 120, 40)
        colour = astop.lines_to_ansi(lines, 120, color=True)
        mono = astop.lines_to_ansi(lines, 120, color=False)
        self.assertIn("\x1b[1;36m", colour)                  # bold cyan titles
        self.assertNotRegex(mono, r"\x1b\[[0-9;]*3[0-7]m")   # no colour codes at all
        strip = lambda s: re.sub(r"\x1b\[[0-9;]*m", "", s)    # noqa: E731
        self.assertEqual(strip(colour), strip(mono))

    def test_incremental_drawing_matches_full_render(self):
        """draw() rewrites only changed spans; the screen must equal a full render."""

        class FakeScreen:
            def __init__(self, h, w):
                self.h, self.w = h, w
                self.erase()

            def getmaxyx(self):
                return self.h, self.w

            def erase(self):
                self.grid = [[" "] * self.w for _ in range(self.h)]

            def move(self, y, x):
                self.y, self.x = y, x

            def clrtoeol(self):
                for x in range(self.x, self.w):
                    self.grid[self.y][x] = " "

            def addstr(self, y, x, t, attr=0):
                for i, ch in enumerate(t):
                    if x + i < self.w:
                        self.grid[y][x + i] = ch

            def refresh(self):
                pass

            def text(self):
                return "\n".join("".join(r).rstrip() for r in self.grid).rstrip()

        names = fixture_dirs()
        args = astop.parse_args([])
        ui = {"cores": True, "interval": 1.0, "self": None}
        scr = FakeScreen(40, 120)
        h = astop.History()
        frames = []
        for i, name in enumerate(names * 2):
            snap, *_ = snapshot_from_fixture(name)
            snap["procs"] = astop.derive_procs(
                {p: {"pid": p, "comm": f"process-{p}", "cpu": float((p * (i + 3)) % 97),
                     "rss": 4096 * p, "user": "user", "kthread": False} for p in range(1, 40)},
                [], "cpu", None)
            h.add(snap)
            astop.draw(scr, snap, args, None, ui, h)
            frames.append(scr.text())
            want = astop.lines_to_text(ui["frame"], 120).rstrip()
            self.assertEqual(scr.text(), want)
        self.assertGreater(len(set(frames)), 1)

    def test_busy_ane_panel_stands_out(self):
        snap, h = self.snap(fixture_dirs()[0])
        snap["ane"] = {"state": "active", "dt_nodes": [], "clients": [], "devices": [
            {"name": "npu@0", "busy_pct": 35.0, "jobs_per_s": 48.0, "busy_ns": 1, "jobs": 1,
             "counters": {}, "runtime_status": "active", "wedged": 0}]}
        lines, _ = self.render(snap, h, 120, 40)
        styles = {st for ln in lines for t, st in ln if "ANE" in t}
        self.assertIn("active", styles)
        snap["ane"]["devices"][0]["busy_pct"] = 0.0
        lines, _ = self.render(snap, h, 120, 40)
        styles = {st for ln in lines for t, st in ln if "ANE" in t}
        self.assertIn("dim", styles)


class ScrubberTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Tree(os.path.join(self.tmp.name, "live"))
        self.out = os.path.join(self.tmp.name, "out")

    def tearDown(self):
        self.tmp.cleanup()

    def test_recording_scrubs_identifying_data(self):
        t = self.t
        minimal_host(t)
        with open(os.path.join(t.root, "proc/stat")) as fh:
            t.w("/proc/stat", fh.read() + "btime 1700000123\n")
        t.w("/proc/swaps", "Filename\tType\tSize\tUsed\tPriority\n"
            "/srv/private-volume/swapfile file 100 0 -1\n/dev/zram0 partition 100 0 100\n")
        t.w("/sys/class/net/wlan0/device/uevent",
            "DRIVER=brcmfmac\nMODALIAS=sdio:c00v02D0\nINTERFACE=wlan0\n")
        t.w("/sys/block/nvme0n1/device/uevent", "DRIVER=nvme\nNVME_SERIAL=ABC123SERIAL\n")
        t.w("/proc/net/dev", "Inter-| Receive\n face |bytes\n"
            "  wlan0: 1 0 0 0 0 0 0 0 2 0 0 0 0 0 0 0\n"
            "tailscale0: 1 0 0 0 0 0 0 0 2 0 0 0 0 0 0 0\n"
            "veth1a2b: 1 0 0 0 0 0 0 0 2 0 0 0 0 0 0 0\n")
        t.w("/proc/diskstats", " 259 0 nvme0n1 0 0 1 0 0 0 1 0 0 0 0\n"
            " 253 0 dm-0 0 0 1 0 0 0 1 0 0 0 0\n")
        t.w("/sys/class/drm/renderD128/device/uevent",
            "DRIVER=asahi\nOF_NAME=gpu\nMODALIAS=of:Ngpu\nSERIAL=XYZ\n")
        t.link("/proc/77/fd/5", "/dev/dri/renderD128")
        t.link("/proc/77/fd/1", "/srv/private-volume/secret.txt")
        t.w("/proc/77/comm", "my-secret-app\n")
        t.w("/proc/77/fdinfo/5", "drm-driver:\tasahi\ndrm-client-id:\t3\n"
            "drm-client-name:\tsomeone's game\n")
        src = astop.RecordingSource(self.out, root=t.root)
        c = astop.Collector(src, procs=False)
        c.discover()
        c.sample(full_scan=True)
        files = {}
        for d, _, fs in os.walk(self.out):
            for f in fs:
                p = os.path.join(d, f)
                if not os.path.islink(p):
                    with open(p) as fh:
                        files[os.path.relpath(p, self.out)] = fh.read()
        blob = "\n".join(files.values())
        for secret in ("my-secret-app", "1700000123", "someone", "private-volume", "MODALIAS",
                       "SERIAL",
                       "tailscale0", "veth1a2b", "dm-0", "INTERFACE"):
            self.assertNotIn(secret, blob, secret)
        self.assertEqual(files["proc/77/comm"], "process-one\n")
        self.assertIn("btime 0", files["proc/stat"])
        self.assertIn("/swapfile-1", files["proc/swaps"])
        self.assertIn("/dev/zram0", files["proc/swaps"])
        self.assertIn("wlan0:", files["proc/net/dev"])
        self.assertIn("nvme0n1", files["proc/diskstats"])
        self.assertFalse(os.path.lexists(os.path.join(self.out, "proc/77/fd/1")))
        self.assertEqual(os.readlink(os.path.join(self.out, "proc/77/fd/5")), "/dev/dri/renderD128")

    def test_stand_ins_are_stable_per_pid(self):
        s = astop.Scrubber()
        self.assertEqual(s.text("/proc/5/comm", "a\n"), "process-one\n")
        self.assertEqual(s.text("/proc/9/comm", "b\n"), "process-two\n")
        self.assertEqual(s.text("/proc/5/comm", "a\n"), "process-one\n")
        for i in range(30):
            s.stand_in(100 + i)
        self.assertEqual(s.stand_in(129), "process-32")


class CliTests(unittest.TestCase):
    def test_once_json_on_fixture(self):
        names = fixture_dirs()
        if not names:
            self.skipTest("no fixtures")
        root = os.path.join(FIXTURES, names[0], "sample1")
        out = subprocess.run([sys.executable, os.path.join(REPO, "astop.py"), "--once", "--json",
                              "--interval", "0.01", "--root", root, "--no-hostname"],
                             check=True, capture_output=True, text=True).stdout
        snap = json.loads(out)
        self.assertEqual(snap["schema"], astop.SCHEMA)
        for k in ("cpu", "ane", "gpu", "sensors", "memory", "pressure", "drm", "self"):
            self.assertIn(k, snap)

    def test_once_text_ascii(self):
        names = fixture_dirs()
        if not names:
            self.skipTest("no fixtures")
        root = os.path.join(FIXTURES, names[0], "sample1")
        out = subprocess.run([sys.executable, os.path.join(REPO, "astop.py"), "--once",
                              "--interval", "0.01", "--root", root, "--ascii", "--width", "80",
                              "--no-hostname"],
                             check=True, capture_output=True, text=True).stdout
        self.assertIn("CPU", out)
        out.encode("ascii")   # no block characters in --ascii mode


if __name__ == "__main__":
    unittest.main()
