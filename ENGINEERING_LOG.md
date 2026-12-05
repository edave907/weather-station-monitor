# Engineering Log

Dated record of significant work on the weather station project. Newest entries at the bottom.
Open work items live in `TODO.md`.

## History before this log (from git)

| Date | Commit | Summary |
|---|---|---|
| 2025-10-03 | `1cf9049` | Initial commit: Weather Station Monitor (MQTT → SQLite → GUI) |
| 2025-10-04 | `3d4cc36` | 3D magnetic flux visualization with 2D polar charts |
| 2025-10-04 | `d99ffd0` | Performance optimizations; HMC5883L calibration integration |
| 2025-11-16 | `a8696ab` | Deployment plan; USGS magnetic flux comparison |
| 2025-11-16 | `31498f9` | Dev scripts pointed at production DB |
| 2025-12-25 | `5c832ff` | GUI chart timezone bug fix (see `TIMEZONE_BUG_LESSONS_LEARNED.md`) |
| 2026-01-08 | `3fb3d59` | Virtual observatory module, validation tests, deployment configs |
| 2026-01-08 | `665233e` | Temperature (°F), Pressure (inHg) charts; PDF export |
| 2026-05-12 | — | Incident: GUI at 100% CPU / 10.5 GB RSS after 16 days uptime; process killed. RCA filed (`RCA_2026-05-12_weather_gui_runaway_cpu_and_memory.md`), fix left open |

## 2026-12-05 — Baseline cleanup, GUI systemd guard, GUI leak root cause

### Problem
Resuming after ~7 months. Working tree had ~18 untracked files, and the May 2026 GUI
runaway-memory RCA had open remediation with no operational guard in place.

### Results

**Repo cleanup** (commit `0ce2259`)

| Item | Action |
|---|---|
| RCA, `requirements.lock` | committed |
| `junk`, `nohup.out`, `synthetic_observatory.txt` | deleted (scratch notes, stale traceback, pasted transcript) |
| Timestamped PNG/PDF exports, `irradiance_*.csv`, screenshot | kept on disk, patterns added to `.gitignore` |

**System state:** `weather-daemon` active; weather and magnetometer data current;
DB 1.39 GB, ~6.95 M weather rows, journal mode `delete`.

**GUI leak harness** (`tools/gui_leak_harness.py`, Xvfb, 480 refreshes at 150 ms, range "1 Hour", 3 charts)

| Mode | RSS after warm-up → end | Growth |
|---|---|---|
| `threaded` (production code path) | 105.7 → 116.0 MB, monotonic | **+12.2 MB (~25 KB/refresh)** |
| `sync` (`refresh_charts` on Tk main thread) | 103.5 → 104.6 MB, plateau | +2.2 MB, flat after iteration ~100 |

**Range query cost** (DB is not a factor)

| Range | Sample interval | Rows (weather/flux) | Query time | `process_magnetic_flux_data` |
|---|---|---|---|---|
| 1 Hour | 1 | 711 / 711 | <0.01 s | 0.10 s |
| 24 Hours | 8 | 2158 / 2158 | 0.04 s | 0.98 s |
| 7 Days | 60 | 2014 / 2014 | 0.25 s | ~1 s (same N×M size) |

### Details

- **Root cause:** the threaded refresh path, not matplotlib's `fig.clear()`, the chart
  cache, or SQLite cursors (RCA suspects A/B/D are cleared). `refresh_charts_background()` starts a new
  thread on every refresh, with no overlap guard. That thread mutates `self.fig` and calls Tk
  (`time_range_var.get()`, `root.after()`) while the main thread runs
  `tight_layout()`/`draw()` on the same Figure. py-spy and faulthandler dumps captured
  both threads inside the same Figure at the same moment. `refresh_data()` also re-enters the event loop
  through `root.update()`.
- At the harness rate the leak projects to ~1.2 GB over the 46 k refreshes in 16 days. The
  10.5 GB seen in production probably also reflects longer ranges, overlapping threads when
  a refresh took longer than 30 s, and the O(N×M) flux alignment (~1 s of CPU per refresh at
  24 h/7 d). Not reproduced beyond the harness.
- **Side finding:** GUI reads hit `sqlite3.OperationalError: database is locked` twice while
  the daemon was writing (rollback-journal mode; `with sqlite3.connect()` never closes
  connections and uses the default 5 s timeout).
- **Fix deferred by decision.** The proposed changes are recorded in `TODO.md`, to be folded
  into upcoming work. No changes were made to `weather_gui_tk.py` or `database.py`.
- **Operational guard (RCA §4.1) installed** as systemd user units in `deploy/systemd-user/`,
  symlinked into `~/.config/systemd/user/`:
  - `weather_gui.service`: venv Python, `Restart=on-failure`, `MemoryMax=2G`, and
    DISPLAY/XAUTHORITY inherited from the user manager. The RCA draft had the wrong
    `DISPLAY=:0` (the session is on `:1`) and the wrong interpreter.
  - `weather_gui-restart.timer` / `.service`: `systemctl --user restart` daily at 04:00.
  - Open question (in `TODO.md`): the service is enabled at login and the timer relaunches
    the GUI even after the user closes it. The choice between always-on and on-demand is pending.
- `py-spy` 0.4.4 installed in the venv as a dev tool (not in `requirements.txt`).
  `kernel.yama.ptrace_scope=0`, so attaching needs no sudo.

### Usage

```bash
# GUI under systemd
systemctl --user start|stop|status weather_gui
journalctl --user -u weather_gui -f
systemctl --user list-timers weather_gui-restart.timer

# Leak harness (expect flat RSS in threaded mode once TODO fixes land)
TM_FRAMES=0 xvfb-run -a venv/bin/python tools/gui_leak_harness.py --mode threaded --iters 500
TM_FRAMES=0 xvfb-run -a venv/bin/python tools/gui_leak_harness.py --mode sync --iters 500
TM_FRAMES=10 ...   # add tracemalloc line-level growth report (much slower)

# Live stack of the running GUI
venv/bin/py-spy dump --pid $(systemctl --user show -p MainPID --value weather_gui)
```
