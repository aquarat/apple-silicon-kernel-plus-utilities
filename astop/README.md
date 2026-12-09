# astop (apple-silicon-top)

A terminal dashboard for Apple Silicon Macs running Linux (Asahi), in the spirit of macOS's
`mactop`. It shows, every second:

- **CPU**: load and frequency per cluster (E and P cores, from the cpufreq policies: current MHz
  and the average over the interval) and per-core bars.
- **ANE**: Neural Engine busy % and jobs/s from the driver's `ane_stats` counters, its runtime-PM
  state, and the processes using it, from DRM fdinfo.
- **GPU**: utilisation per engine from the standard `drm-engine-*` fdinfo keys. Until the `asahi`
  driver prints them, the row says "utilisation not reported by driver".
- **Power**: every SMC power sensor the machine has (`macsmc_hwmon`), battery state on laptops.
- **Temperatures, fans, voltages and currents** from the SMC and other labelled hwmon sensors.
- **Memory**: used/available, swap, zram and zswap, and pressure stall information (PSI).
- **Network and disk** throughput of the physical interfaces and whole disks.
- **History**: sparklines of CPU, GPU, ANE and system power over the last minute or two.
- **Top processes**: PID, user, command, CPU %, RSS, and GPU % and ANE % from fdinfo, sortable.

It is one Python 3 file using only the standard library (curses), needs no root for the default
view, and uses under 1 % of one core at a 1 s refresh.

## Screenshots (text)

MacBook Pro 14" M1 Pro serving Immich machine learning on the Neural Engine, run as root so the
ANE worker (a root service) shows in the process table, sorted by ANE:

```
apple-silicon-top  Apple MacBook Pro (14-inch, M1 Pro, 2021)  7.3.7-900.asahiwip.plus3.fc44.aarch64+

CPU      16%   load 0.87 1.72 1.88
 E   0-1     43% ▕████████████▊                 ▏  2064 MHz  (avg 1501, max 2064)
 P0  2-4      8% ▕██▌                           ▏  1524 MHz  (avg 973, max 3036)
 P1  5-7      7% ▕██                            ▏  2904 MHz  (avg 1074, max 3036)
cores   0 ██▌···  43%  1 ██▋···  43%  2 ▋·····  11%  3 ▌·····   7%  4 ▍·····   6%  5 ▍·····   5%
        6 ▌·····   8%  7 ▍·····   7%

ANE      13% ▕████                          ▏    19 jobs/s  active  npu@285c04000
 users 2760470 process-one 14% 2.19 GiB
GPU    asahi: utilisation not reported by driver  (11 open clients)

POWER  Total System 6.10 W  AC Input 7.88 W  3.8 V Rail 3.64 W  Heatpipe 4.60 W
BATT   49%  Not charging  0.00 W  AC online
TEMP   nvme Composite 38.9°C  macsmc_battery 37.6°C  NAND Flash 40.0°C  Battery Hotspot 37.6°C
       Charge Regulator 41.0°C  WiFi/BT Module 43.1°C
FANS   Fan 1 2321 rpm  Fan 2 2513 rpm
ELEC   AC Input Current 0.40 A  Charger Input Voltage 19.60 V  Battery Voltage 11.49 V

MEM      69% ▕████████████████████▊         ▏ used 10.51 GiB / 15.22 GiB  avail 4.71 GiB
SWAP   swap 1.25 GiB / 8.00 GiB  zswap 133 MiB in 46 MiB
PSI10  cpu some 17.85%   memory some 0.00% full 0.00%   io some 0.00% full 0.00%
IO     net rx 742.9 kB/s  tx 22.8 kB/s    disk read 0 B/s  write 3.6 MB/s

PROCS  364 processes, sorted by ANE
    PID USER      COMMAND              CPU%       RSS  GPU%  ANE%
2760470 root      process-one          61.2  2.43 GiB          14
2857235 root      process-two           5.0   135 MiB   n/a
1497873 root      process-two           5.0   135 MiB   n/a
2731585 root      process-two           3.6   147 MiB   n/a
   1212 user      process-three         3.3   253 MiB
2731612 root      process-two           3.3   147 MiB   n/a

astop 2.28% cpu, 24 MiB  fdinfo: all processes (root)
```

(Process names are replaced with `process-one`, `process-two`, ... and personal and service
user names with `user`/`svc` in these samples.) `n/a` in the GPU column: the
process has the GPU open, but the driver does not report usage yet.
The footer's CPU figure is for the last interval (`--once` includes start-up); averages are
under "Overhead". The interactive view adds a `HIST` block of sparklines and a key line.

MacBook Pro 14" M1 Max on a stock 7.1 kernel (no ANE node in its device tree), as a normal user:

```
apple-silicon-top  Apple MacBook Pro (14-inch, M1 Max, 2021)  7.1.13-401.asahi.vmapple2.fc44.aarch64

CPU       0%   load 0.39 0.23 0.14
 E   0-1      1% ▕▎                             ▏   600 MHz  (avg 600, max 2064)
 P0  2-5      0% ▕▏                             ▏  1752 MHz  (avg 777, max 3036)
 P1  6-9      0% ▕                              ▏   600 MHz  (avg 600, max 3036)
cores   0 ▏·····   1%  1 ······   0%  2 ······   1%  3 ······   0%  4 ······   0%  5 ······   0%
        6 ······   0%  7 ······   0%  8 ······   0%  9 ······   0%

ANE    no Neural Engine in the device tree
GPU    asahi: utilisation not reported by driver  (17 open clients)

POWER  Total System 6.17 W  AC Input 5.62 W  3.8 V Rail 3.46 W  Heatpipe 3.45 W
BATT   90%  Not charging  0.00 W  AC online
TEMP   nvme Composite 38.9°C  NAND Flash 41.0°C  Battery Hotspot 38.3°C  Charge Regulator 52.5°C
       WiFi/BT Module 56.3°C  macsmc_battery 38.3°C
FANS   Fan 1 4422 rpm  Fan 2 4756 rpm
ELEC   AC Input Current 0.28 A  Charger Input Voltage 19.74 V  Battery Voltage 12.54 V

MEM      20% ▕█████▉                        ▏ used 6.11 GiB / 30.88 GiB  avail 24.78 GiB
SWAP   swap 0 B / 20.00 GiB  zram0 16 KiB in 48 KiB
PSI10  cpu some 0.44%   memory some 0.00% full 0.00%   io some 0.00% full 0.00%
IO     net rx 985 B/s  tx 130 B/s    disk read 0 B/s  write 0 B/s

PROCS  330 processes, sorted by CPU
    PID USER      COMMAND              CPU%       RSS  GPU%  ANE%
   3287 user      process-one           2.0    87 MiB
   2230 root      process-two           1.0    49 MiB
    721 svc       process-three         0.5     6 MiB
    722 root      [process-four]        0.5         -
   1519 user      process-five          0.5   613 MiB   n/a
      1 root      process-six           0.0    27 MiB
      2 root      [process-seven]       0.0         -
      3 root      [process-eight]       0.0         -

astop 2.90% cpu, 87 MiB  fdinfo: own processes only (266 others need root)
```

Mac Studio M1 Max (no ANE in its device tree, no battery), with `--no-procs`:

```
apple-silicon-top  Apple Mac Studio (M1 Max, 2022)  7.3.4-900.asahiwip.plus5.fc44.aarch64+16k  13:56

CPU       3%   load 0.10 0.26 1.38
 E   0-1     11% ▕███▍                          ▏  1332 MHz  (avg 691, max 2064)
 P0  2-5      1% ▕▎                             ▏  2676 MHz  (avg 861, max 3036)
 P1  6-9      1% ▕▌                             ▏   828 MHz  (avg 812, max 3036)
cores   0 ▉·····  14%  1 ▌·····   9%  2 ······   1%  3 ▏·····   2%  4 ······   0%  5 ······   0%
        6 ······   0%  7 ▎·····   3%  8 ······   0%  9 ▏·····   2%

ANE    no Neural Engine in the device tree
GPU    asahi: utilisation not reported by driver  (2 open clients)

POWER  Total System 15.66 W  AC Input 14.46 W  3.8 V Rail 10.58 W
TEMP   nvme Composite 38.9°C  NAND Flash 41.0°C  end0 PHY 69.0°C  end0 MAC 69.0°C
FANS   Fan 1 1322 rpm  Fan 2 1330 rpm
ELEC   AC Input Current 1.18 A  AC Input Voltage 12.19 V

MEM      63% ▕███████████████████           ▏ used 39.80 GiB / 62.76 GiB  avail 22.95 GiB
SWAP   swap 3.45 GiB / 24.00 GiB  zram0 3.08 GiB in 2.41 GiB
PSI10  cpu some 1.93%   memory some 0.00% full 0.00%   io some 0.00% full 0.00%
IO     net rx 356.9 kB/s  tx 432.6 kB/s    disk read 0 B/s  write 0 B/s
```

The GPU row and GPU column once the `asahi` driver prints `drm-engine-vertex`,
`drm-engine-fragment` and `drm-engine-compute` (rendered from a synthetic fdinfo tree in that
format, sorted by GPU):

```
GPU    compute 52%  fragment 41%  vertex 18%   (3 clients, own processes)
    PID USER      COMMAND              CPU%       RSS  GPU%  ANE%
   4200 user      process-one          50.0  1.37 GiB    52
   4100 user      process-two          10.0   312 MiB    41
```

## Running it

```
python3 astop.py                 # interactive
python3 astop.py --once          # two samples one interval apart, printed as text
python3 astop.py --once --json   # the same as one JSON object
python3 astop.py --json          # one JSON object per interval (or --count N / --duration S)
python3 astop.py -s mem -p 20 --once   # 20 process rows sorted by memory
sudo python3 astop.py            # include other users' processes in the GPU/ANE columns
```

To install it, copy the file: `sudo install -o root -g root -m 0755 astop.py /usr/local/bin/astop`
(remove it with `sudo rm /usr/local/bin/astop`). It needs Python 3.9 or newer; Fedora Asahi
Remix has it, with curses. It reads only sysfs and procfs and writes nothing, except
`--record DIR` (below).

Keys: `q` quit, `+`/`-` refresh interval, `c`/`m`/`g`/`a`/`p` sort the process table by CPU,
memory, GPU, ANE or PID, `k` show or hide the per-core bars. The process table fills whatever
height the terminal has left; on short terminals the blank separator lines go first.

Options: `-i/--interval` (default 1 s), `-s/--sort`, `-p/--procs N` (rows for `--once`/`--count`,
default 10, and `--json`, default 20), `--proc-interval` (process table sweep, default 3 s),
`--no-procs`, `--scan-interval` (DRM client rescans, default 20 s), `--no-cores`,
`--no-hostname`, `--width`, `--ascii`, `--self-stats` (the tool's own CPU time and peak RSS on
exit). `--help` lists them all.

## What it counts, and how

- **CPU % per process** is per core, as in `top`: a process using two cores shows 200 %.
- **GPU % per process**: for each GPU client (DRM file) the process owns, its busiest engine over
  the interval, summed over its clients and capped at 100 %. Mesa opens two DRM files per process
  and only one usually carries work; each `drm-client-id` is counted once. The **device GPU %**
  (the history sparkline and `gpu.busy_pct` in JSON) is the busiest engine across all visible
  clients. Engines such as vertex and fragment run at the same time, so adding engines would
  overstate how busy the GPU is; the per-engine figures are shown on the GPU row.
- **ANE %** per process is its `drm-engine-ane` time over the interval; the device ANE % comes from
  the driver's `ane_stats` and does not need root.
- **Without root** only your own processes' fdinfo is readable, so the GPU and ANE columns and the
  GPU total cover your processes; CPU % and RSS are shown for every process.

## What needs root

Only other users' entries in the GPU and ANE columns: `/proc/<pid>/fd` and `/proc/<pid>/fdinfo`
need ptrace-read access to the process. The footer says how many processes were not readable.
Everything else, including the device-wide ANE row and CPU %/RSS of every process
(`/proc/<pid>/stat` is world-readable), works as a normal user. `cpuinfo_cur_freq` is root-only,
so astop uses `scaling_cur_freq` and `stats/time_in_state`.

## Data sources

| Row | Source | Root | Notes |
|---|---|---|---|
| CPU load | `/proc/stat` per CPU | no | busy = total - idle - iowait |
| Clusters | `/sys/devices/system/cpu/cpufreq/policy*/related_cpus`, `cpu*/cpu_capacity` | no | a cluster whose capacity is below the maximum is E; others P |
| Frequency | `policy*/scaling_cur_freq`; interval average from `policy*/stats/time_in_state` | no | the average counts idle time at that frequency too |
| ANE busy, jobs/s | `/sys/class/accel/accel*/device/ane_stats` (`busy_ns`, `jobs`), or the `ane_stats` of the device-tree node's platform device | no | device-wide; `busy_ns` grows when a job completes |
| ANE state | `<device>/power/runtime_status`, `<device>/wedged` | no | |
| ANE presence | `/proc/device-tree/soc/{ane,npu}@*/compatible` and `status` | no | tells "no ANE" from "driver not loaded" or "disabled" |
| Per-process GPU/ANE | DRM fdinfo of `/dev/dri/*` and `/dev/accel/*` fds: `drm-driver`, `drm-client-id`, `drm-engine-<name>`, `drm-engine-capacity-<name>`, memory keys | other users' processes | any driver, any engine names |
| Processes | `/proc/<pid>/stat` (CPU time, RSS, threads, name), owner from `/proc/<pid>` | no | |
| Power | `/sys/class/hwmon/*/power*_input` with `_label` | no | enumerated, never assumed |
| Temperatures, fans, V, A | `/sys/class/hwmon/*/{temp,fan,in,curr}*_input` with labels; unlabelled sensors only from SMC chips | no | read every 5 s |
| Battery, AC | `/sys/class/power_supply/*` of type `Battery`/`Mains` | no | read every 5 s; serial numbers are never read |
| Memory | `/proc/meminfo`; `/proc/swaps`, `/sys/block/zram*/mm_stat` | no | used = MemTotal - MemAvailable; swap every 5 s |
| PSI | `/proc/pressure/{cpu,memory,io}` (`avg10`) | no | read every 2 s (the kernel's update period) |
| Network | `/proc/net/dev`, interfaces with a `device` in `/sys/class/net` | no | physical interfaces only (no lo, bridges, veth) |
| Disk | `/proc/diskstats`, disks with a `device` in `/sys/block` | no | whole disks only (no partitions, zram, loop, dm) |

What three machines expose (December 2026):

| | Mac Studio M1 Max (J375c) | MacBook Pro 14" M1 Max (J314c) | MacBook Pro 14" M1 Pro (J314s) |
|---|---|---|---|
| Kernel | 7.3.4 | 7.1.13 (stock) | 7.3.7 |
| CPU clusters | E 0-1, P0 2-5, P1 6-9 | E 0-1, P0 2-5, P1 6-9 | E 0-1, P0 2-4, P1 5-7 |
| ANE | no DT node | no DT node on this kernel | `npu@285c04000`, `ane_stats`, per-client fdinfo with apple-ane 0.5.14.7 |
| GPU fdinfo (`asahi`) | no `drm-*` keys | no `drm-*` keys | `drm-driver`, `drm-client-id` only |
| SMC power | Total System, AC Input, 3.8 V Rail | the same plus Heatpipe | the same plus Heatpipe |
| SMC temperatures | NAND Flash | NAND Flash, Battery Hotspot, Charge Regulator, WiFi/BT Module | the same |
| Fans | 2 | 2 | 2 |
| Battery | none | `macsmc-battery` | `macsmc-battery` |

Not available on Linux today, unlike on macOS: a CPU/GPU/ANE split of power (the SMC sensors are
system-wide rails), GPU frequency, and DRAM bandwidth.

## JSON output and reuse

`--json` prints one object per interval (`--once --json` prints one). The fields are stable
within a `schema` number (1); fields are only ever added within a schema. `cpu` (clusters,
cores), `ane` (state, devices with `busy_pct`, `jobs_per_s` and the raw `busy_ns`/`jobs`
counters, clients), `gpu` (state, engines, `busy_pct`, clients), `drm` (every DRM client with raw
`engines_ns`, `memory`, and how many processes were readable), `procs` (`sort`, `count` and the
top `rows`: pid, user, comm, cpu, rss, threads, gpu, ane), `net` and `disk` (totals and per
device, raw byte counters and rates), `sensors`, `battery`, `memory`, `pressure`, `self` (the
tool's own CPU % and RSS). Rates are `null` on the first sample.

The collection code has no curses dependency: a program can `import astop`, keep one
`astop.Collector()` and call `collect()`, or read `astop.py --json` from a pipe. Raw counters are
included so an exporter can publish counters rather than rates.

## Overhead

Measured at the default 1 s refresh with `/usr/bin/time` around the run (includes about 0.05 s
of interpreter start-up) and the tool's own `--self-stats`; interactive runs in a 110x45
pseudo-terminal with sort keys pressed. CPU as % of one core (`time` / self):

| Machine | Mode | Length | CPU % | Peak RSS |
|---|---|---|---|---|
| Mac Studio M1 Max, busy (~340 processes, ~65 of them active) | `--json` | 150 s | 0.65 / – | 23 MiB |
| same | `--count` text | 150 s | 0.63 / – | 23 MiB |
| same | interactive | 150 s | 0.92 / 0.89 | 22 MiB |
| MacBook Pro M1 Pro, serving ML and video | `--json` | 180 s | 0.82 / 0.78 | 22 MiB |
| same | interactive | 150 s | 0.83 / 0.79 | 23 MiB |
| MacBook Pro M1 Max, idle desktop | `--json` | 180 s | 0.66 / 0.63 | 86 MiB* |
| same | interactive | 150 s | 0.81 / 0.77 | 89 MiB* |

\*Transparent huge pages set to `always` on that machine: a bare `python3 -c pass` already has a
76 MiB RSS there.

At a real 1 s cadence each step costs about ten times what it costs in a tight loop (low clocks,
cold caches): reading one `/proc/<pid>/stat` costs about 25 µs, listing `/proc` with 1200 PIDs
about 5 ms. Version 0.1 (no process table) used 0.5-0.7 %; the first process table, which read
every process every 2 s, took the interactive view to 1.14 %.

What keeps it low:

- Each refresh reads a few dozen small files with one `read()` each; slow-changing values
  (temperatures, fans, battery, swap) every 5 s, PSI every 2 s.
- The process table is swept every 3 s. Reading `/proc/<pid>/stat` costs the kernel about 25 µs
  per process (it sums the times of every thread), so a sweep reads only processes that used CPU
  at their last read and new ones; idle processes are re-read every 9 s and idle kernel threads
  every 45 s (a busy host can have a thousand idle kworkers). A skipped process's CPU % at its
  next read is the average since its previous read, so the figures stay right.
- `/proc` is listed at most every 5 s, only when the fork counter in `/proc/stat` moved, and the
  process table and the DRM client search share that listing (listing `/proc` costs a few ms on
  a host with a thousand PIDs). A new process is scanned for DRM
  files on the refresh after it appears (most processes on a busy host live under a second), and
  for its first 10 s whenever its open files change; other processes every 20 s if their open
  files changed, and all of them every 5 minutes.
- The sorted process table is rebuilt only when it was swept or a DRM client reports usage, and
  only the rows shown are copied. The interactive view rewrites only the screen lines that
  changed.
- For the lowest overhead use `--no-procs` or a longer `-i`.

## Tests

```
python3 -m unittest discover -s tests -v
```

`tests/fixtures/<model>/` holds two recorded samples from three machines (sysfs and procfs files
only: numbers, sensor and device labels, stand-in process names). The tests derive
a snapshot from each and render it. Synthetic trees cover what the hardware doesn't show yet: GPU
and ANE fdinfo with engine keys (including the `asahi` vertex/fragment/compute keys and Mesa's
two files per process), shared client ids, driver not loaded, hosts without cpufreq, hwmon or
DRM devices, counter resets, the process table's sweeps, network and disk rates, sparklines and
terminal-height layout.

Record a new fixture with `python3 astop.py --record tests/fixtures/<name>`: it reads two samples
one interval apart and copies exactly the files it read, reproducing sysfs symlinks. Recordings
are scrubbed so they can be shared:

- process names become `process-one`, `process-two`, ...; user names are never recorded, and the
  process table is not recorded at all;
- fd links are copied only when they point at a DRM device; `drm-client-name` lines are dropped;
- the boot time (`btime`) becomes 0, `meta.json` keeps only the date and the interval (monotonic
  timestamps would give away the uptime);
- uevent files keep only `DRIVER`, `OF_NAME` and `OF_FULLNAME` (no `MODALIAS`, serials or
  product ids); swap files become `/swapfile-1`, ...;
- `/proc/net/dev` and `/proc/diskstats` keep only the physical interfaces and whole disks astop
  reads.

Battery serial numbers and manufacture dates are never read. Check a recording before
publishing it anyway: `grep -r` it for your host name and user name.

## Limitations

- GPU utilisation needs the `drm-engine-*` keys in the `asahi` driver, which are not in a released
  kernel yet.
- Per-process ANE usage needs an ANE driver that prints `drm-engine-ane` (apple-ane 0.5.14.7 or
  later). Older drivers still show the process holding the ANE open, with `n/a`.
- `busy_ns` advances when a job completes, so a single job longer than the interval shows up in
  the interval it finishes in.
- A new process appears in the process table within about 5-8 s; one that was idle and starts
  working within 9 s (kernel threads 45 s); a long-running process that opens a DRM device on a reused fd number can take up
  to 5 minutes to get its GPU/ANE column.
