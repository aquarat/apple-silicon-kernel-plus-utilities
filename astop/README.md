# astop (apple-silicon-top)

A terminal dashboard for Apple Silicon Macs running Linux (Asahi), in the spirit of macOS's
`mactop`. It shows, every second, in bordered panels (two columns on terminals 100 columns wide
or more):

- **CPU**: load and frequency per cluster (E and P cores, from the cpufreq policies: current MHz
  and the average over the interval) and per-core gauges.
- **ANE**: Neural Engine busy % and jobs/s from the driver's `ane_stats` counters, its runtime-PM
  state, and the processes using it, from DRM fdinfo.
- **GPU**: utilisation per engine from the standard `drm-engine-*` fdinfo keys. Until the `asahi`
  driver prints them, the row says "utilisation not reported by driver".
- **Power**: every SMC power sensor the machine has (`macsmc_hwmon`), battery state on laptops.
- **Temperatures, fans, voltages and currents** from the SMC and other labelled hwmon sensors.
- **Memory**: used/available, swap, zram and zswap, and pressure stall information (PSI).
- **Network and disk** throughput of the physical interfaces and whole disks.
- **History**: sparklines of CPU, GPU, ANE and system power inside their panels.
- **Top processes**: PID, user, command, CPU %, RSS, and GPU % and ANE % from fdinfo, sortable,
  full-width below the panels.

Colour carries meaning: labels are dim, values bright, and load, busy %, memory, pressure and
temperatures turn green, yellow or red at fixed thresholds. An idle ANE or GPU panel is dim; a
busy one gets a coloured title and border. On short terminals the least useful panels condense
or go first, so even 80x24 shows CPU, ANE/GPU, power, memory and the top processes.

It is one Python 3 file using only the standard library (curses), needs no root for the default
view, and uses under 1 % of one core at a 1 s refresh.

## Screenshots (text)

A 120x40 terminal on a MacBook Pro 14" M1 Pro serving machine learning on the Neural Engine. In
colour, the busy ANE panel has a green title and border, idle panels are dim, and values turn
yellow or red at their thresholds. (The ANE row and its history are samples recorded on the same
machine earlier that day; process names are replaced with `process-one`, `process-two`, ... and
user names with `user`.)

```
astop  Apple MacBook Pro (14-inch, M1 Pro, 2021)  7.3.7-900.asahiwip.plus3.fc44.aarch64+16k  14:54:30  1.0s
╭─ CPU  23%  load 2.24 2.30 2.15 ──────────────────────────╮╭─ ANE  35%  48 jobs/s ────────────────────────────────────╮
│ E  0-1   ███████··············  34%   600 MHz  avg  993  ││ busy ███████·············  35%     48 jobs/s  active     │
│ P0 2-4   ███▍·················  16%  2676 MHz  avg 1463  ││ hist                                                     │
│ P1 5-7   ████▉················  23%  3036 MHz  avg 1784  ││                    ▅▅▅▄▅▅▅▅▅ ▃▅▅▅▅▅▁        ▃▅▅▅▅▅▅▅▅ ▂▆ │
│  0 █▉··· 38%   1 █▌··· 29%   2 ▌···· 11%   3 ▊···· 15%   │╰──────────────────────────────────────────────────────────╯
│  4 █···· 21%   5 ▌···· 10%   6 ▉···· 17%   7 ██▏·· 42%   │╭─ GPU ────────────────────────────────────────────────────╮
│ hist                                                     ││ asahi: utilisation not reported by driver                │
│      ▃▂▃▂▄▂▄▃▂▄▂▄▃▃▄▂▄▂▃▄▂▄▂▄▄▂▄▂▄▂▄▄▂▄▂▄▂▃▄▂▄▂▄▃▂▄▂▄▂▃▄ ││ (3 open clients)                                         │
╰──────────────────────────────────────────────────────────╯╰──────────────────────────────────────────────────────────╯
╭─ Memory  62% used ───────────────────────────────────────╮╭─ Power  20.3 W total system ─────────────────────────────╮
│ used ██████████████▊·········  62%  9.4 GiB / 15.2 GiB   ││ Total System        20.30 W  AC Input            22.37 W │
│ avail 5.8 GiB  swap 1.3 GiB / 8.0 GiB                    ││ 3.8 V Rail           5.80 W  Heatpipe            19.13 W │
│ zswap 140 MiB in 47 MiB                                  ││ battery 49%  Not charging  0.00 W  AC online             │
│ PSI  cpu 9.63  mem 0.00/0.00  io 0.00/0.00               ││ hist ▅▁▆▁▃▄▁▇ ▄▃▂▆ ▇▁▄▄▂▆ ▇ ▅▃▂▇ ▆▁▃▅▂▇ ▅▂▃ min   9.7 W  │
╰──────────────────────────────────────────────────────────╯│      █████████████▇████████▇████▇██████▇███ max  26.0 W  │
╭─ Network / Disk ─────────────────────────────────────────╮╰──────────────────────────────────────────────────────────╯
│ net   rx  582.7 kB/s   tx   30.8 kB/s                    │╭─ Sensors  max 52°C ──────────────────────────────────────╮
│ disk  rd   12.6 MB/s   wr       0 B/s                    ││ nvme Composite       44.9°C  macsmc_battery       40.6°C │
│                                                          ││ NAND Flash           45.4°C  Battery Hotspot      40.6°C │
│                                                          ││ Charge Regulator     51.2°C  WiFi/BT Module       52.3°C │
│                                                          ││ Fan 1              4545 rpm  Fan 2              4869 rpm │
│                                                          ││ AC Input Current     1.15 A  Charger Input Vol   19.46 V │
│                                                          ││ Battery Voltage     11.49 V                              │
╰──────────────────────────────────────────────────────────╯╰──────────────────────────────────────────────────────────╯
╭─ Processes  367 · sorted by CPU · GPU/ANE: own processes only ───────────────────────────────────────────────────────╮
│     PID │ USER      │ COMMAND                                                   │   CPU% │       RSS │  GPU% │  ANE% │
│ ────────┼───────────┼───────────────────────────────────────────────────────────┼────────┼───────────┼───────┼────── │
│ 2857235 │ root      │ process-one                                               │    6.6 │   135 MiB │       │       │
│ 2755627 │ user      │ process-two                                               │    6.6 │  1.85 GiB │   n/a │       │
│ 2731585 │ root      │ process-one                                               │    5.4 │   148 MiB │       │       │
│ 1497873 │ root      │ process-one                                               │    5.2 │   135 MiB │       │       │
│ 2731612 │ root      │ process-one                                               │    3.8 │   147 MiB │       │       │
│    1950 │ root      │ process-three                                             │    2.6 │    23 MiB │       │       │
│    1959 │ root      │ process-four                                              │    2.2 │  1.41 GiB │       │       │
│  678798 │ user      │ process-five                                              │    2.0 │     9 MiB │       │       │
│  678982 │ root      │ process-six                                               │    2.0 │     9 MiB │       │       │
╰──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────╯
fdinfo: own processes only (339 others need root)
q quit   +/- interval 1.0s   c cpu   m mem   g gpu   a ane   p pid   k cores
```

`n/a` in the GPU column: the process has the GPU open, but the driver does not report usage yet.
Run as root, the ANE's own client (a root service there) shows in the process table with its
ANE %.

The same moment on an 80x24 terminal: one column, Sensors, Network / Disk, the per-core gauges
and the sparklines condensed away, ANE and GPU sharing a panel, Power and Memory sharing one:

```
astop  Apple MacBook Pro (14-inch, M1 Pro, 2021)  7.3.7-900.asahiwip.plus3.fc44.
╭─ CPU  23%  load 2.24 2.30 2.15 ──────────────────────────────────────────────╮
│ E  0-1   █████████████▊···························  34%   600 MHz  avg  993  │
│ P0 2-4   ██████▌··································  16%  2676 MHz  avg 1463  │
│ P1 5-7   █████████▌·······························  23%  3036 MHz  avg 1784  │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ ANE / GPU ──────────────────────────────────────────────────────────────────╮
│ ANE ████████████▋·······················  35%     48 jobs/s  active          │
│ GPU asahi: utilisation not reported by driver  (3 open clients)              │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Power / Memory  20.3 W total system  62% used ──────────────────────────────╮
│ Total System                  20.30 W  AC Input                      22.37 W │
│ used ███████████████████████████▏················  62%  9.4 GiB / 15.2 GiB   │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Processes  367 · sorted by CPU · GPU/ANE: own processes only ───────────────╮
│     PID │ USER      │ COMMAND           │   CPU% │       RSS │  GPU% │  ANE% │
│ ────────┼───────────┼───────────────────┼────────┼───────────┼───────┼────── │
│ 2857235 │ root      │ process-one       │    6.6 │   135 MiB │       │       │
│ 2755627 │ user      │ process-two       │    6.6 │  1.85 GiB │   n/a │       │
│ 2731585 │ root      │ process-one       │    5.4 │   148 MiB │       │       │
│ 1497873 │ root      │ process-one       │    5.2 │   135 MiB │       │       │
╰──────────────────────────────────────────────────────────────────────────────╯
fdinfo: own processes only (339 others need root)
q quit   +/- interval 1.0s   c cpu   m mem   g gpu   a ane   p pid   k cores
```

The GPU panel once the `asahi` driver prints `drm-engine-vertex`, `drm-engine-fragment` and
`drm-engine-compute` (rendered from a synthetic fdinfo tree in that format, sorted by GPU):

```
╭─ GPU  52% ───────────────────────────────────────────────────────────────────╮
│ compute  ████████████████████████████████▎·····························  52% │
│ fragment █████████████████████████▍····································  41% │
│ vertex   ███████████▏··················································  18% │
│ hist                                                                         │
│                                     ████████████████████████████████████████ │
│ 2 clients (own processes)                                                    │
╰──────────────────────────────────────────────────────────────────────────────╯
╭─ Processes  2 · sorted by GPU · GPU/ANE: own processes only ─────────────────╮
│     PID │ USER      │ COMMAND           │   CPU% │       RSS │  GPU% │  ANE% │
│    4200 │ user      │ process-one       │   50.0 │  1.37 GiB │    52 │       │
│    4100 │ user      │ process-two       │   10.0 │   312 MiB │    41 │       │
```

`--once` and `--count` print the same layout as plain text (`--color` adds ANSI colour); the
footer's astop CPU figure is for the last interval, and `--once` includes start-up.

## Running it

```
python3 astop.py                 # interactive
python3 astop.py --once          # two samples one interval apart, printed as text
python3 astop.py --once --json   # the same as one JSON object
python3 astop.py --json          # one JSON object per interval (or --count N / --duration S)
python3 astop.py -s mem -p 20 --once   # 20 process rows sorted by memory
python3 astop.py --once --color --width 120 --height 40   # the screen as ANSI text
sudo python3 astop.py            # include other users' processes in the GPU/ANE columns
```

To install it as a package (`/usr/bin/astop`) on Fedora Asahi Remix, see
[Install](../README.md#install): the `astop` RPM is built in the
`aquarat/apple-silicon-kernel-plus` COPR project. Or copy the file:
`sudo install -o root -g root -m 0755 astop.py /usr/local/bin/astop` (remove it with
`sudo rm /usr/local/bin/astop`). It needs Python 3.9 or newer; Fedora Asahi Remix has it, with
curses. It reads only sysfs and procfs and writes nothing, except `--record DIR` (below).

Keys: `q` quit, `+`/`-` refresh interval, `c`/`m`/`g`/`a`/`p` sort the process table by CPU,
memory, GPU, ANE or PID, `k` show or hide the per-core gauges. The process table fills whatever
height the terminal has left.

Layout: from 100 columns, two columns (left CPU, Memory, Network / Disk; right ANE, GPU, Power,
Sensors), below that one column; the process table is always full-width. When the terminal is
too short for at least three process rows, the panels condense in this order: two-row
sparklines become one row, Sensors go, then Network / Disk, the per-core gauges, the
sparklines, the battery row and extra power rows (ANE and GPU then share a panel), the pressure
row, and finally Power and Memory share one panel.

Colour: only the eight basic colours. With `NO_COLOR` set, or on a monochrome terminal, the
meaning is carried by bold, dim and reverse video instead. If the locale or the output is not
UTF-8, boxes, gauges and sparklines are drawn in ASCII (`--ascii` forces it).

Options: `-i/--interval` (default 1 s), `-s/--sort`, `-p/--procs N` (rows for `--once`/`--count`,
default 10, and `--json`, default 20), `--proc-interval` (process table sweep, default 5 s),
`--no-procs`, `--scan-interval` (DRM client rescans, default 20 s), `--no-cores`,
`--no-hostname`, `--width` and `--height` (lay out `--once`/`--count` text for a terminal of
that size), `--color` (ANSI colour in `--once`/`--count` text), `--ascii`, `--self-stats` (the
tool's own CPU time and peak RSS on exit). `--help` lists them all. `--json` output does not
depend on any of the layout options.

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
| Mac Studio M1 Max, busy (~350 processes, ~65 of them active) | `--json` | 150 s | 0.61 / – | 24 MiB |
| same | `--count` text, panel layout | 150 s | 0.71 / – | 24 MiB |
| same | interactive, panel layout | 150 s | 0.93 / 0.89 | 25 MiB |
| MacBook Pro M1 Pro, serving ML and video | interactive, panel layout | 150 s | 0.67 / 0.63 | 25 MiB |
| MacBook Pro M1 Max, idle desktop | interactive, panel layout | 150 s | 0.85 / 0.81 | 89 MiB* |

\*Transparent huge pages set to `always` on that machine: a bare `python3 -c pass` already has a
76 MiB RSS there.

At a real 1 s cadence each step costs about ten times what it costs in a tight loop (low clocks,
cold caches): reading one `/proc/<pid>/stat` costs about 25 µs, listing `/proc` with 1200 PIDs
about 5 ms. Version 0.1 (no process table) used 0.5-0.7 %; the first process table, which read
every process every 2 s, took the interactive view to 1.14 %, and the first version of the
panel layout to 1.06 %. On a busy host the interactive view stays close to the 1 % budget; for
less, use `--no-procs` or a longer `-i`.

What keeps it low:

- Each refresh reads a few dozen small files with one `read()` each; slow-changing values
  (temperatures, fans, battery, swap) every 5 s, PSI every 2 s.
- The process table is swept every 5 s. Reading `/proc/<pid>/stat` costs the kernel about 25 µs
  per process (it sums the times of every thread), so a sweep reads only processes that used CPU
  at their last read and new ones; idle processes are re-read every 20 s and idle kernel threads
  every 90 s (a busy host can have a thousand idle kworkers). A skipped process's CPU % at its
  next read is the average since its previous read, so the figures stay right.
- `/proc` is listed at most every 5 s, only when the fork counter in `/proc/stat` moved, and the
  process table and the DRM client search share that listing (listing `/proc` costs a few ms on
  a host with a thousand PIDs). A new process is scanned for DRM
  files on the refresh after it appears (most processes on a busy host live under a second), and
  for its first 10 s whenever its open files change; other processes every 20 s if their open
  files changed, and all of them every 5 minutes.
- The sorted process table is rebuilt only when it was swept or a DRM client reports usage, and
  only the rows shown are copied; its screen lines are reused until the next sweep. The
  interactive view rewrites only the changed span of each changed line (in a two-column row
  often only one side), about 100 curses calls per frame instead of 270.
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
- A new process appears in the process table within about 5-10 s; one that was idle and starts
  working within 20 s (kernel threads 90 s); a long-running process that opens a DRM device on a reused fd number can take up
  to 5 minutes to get its GPU/ANE column.
