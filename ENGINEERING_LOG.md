# Engineering Log — Weather Station

Significant work on this project, **newest at top**. Format: `## YYYY-MM-DD — Title`
with Problem / Results / Details / Usage sections. Open work lives in `TODO.md`.

File paths in entries before the 2026-12-05 layout migration refer to the old flat
layout (e.g. `weather_gui_tk.py` is now `gui/app.py`); see the migration entry's mapping.

---

## 2026-12-06 — Production cut-over to `station.daemon`

### Results

| Check | Result |
|---|---|
| Process | PID 3260821, `/opt/weatherstation/venv/bin/python -m station.daemon --client-id weatherstation-daemon …`, active since 12:24:44 AKST, 0 restarts |
| Session | `persistent=True, session_present=False` (first start with this id), subscribed QoS 1 |
| Log | fresh `weather_daemon.log`, 11 lifecycle lines; `.log.1` (431 MB) no longer written |
| Data | new weather and flux rows within 3 s; no gap > 7 s in `weather_data` 21:20–21:25 UTC, which spans the mosquitto restart and the daemon restart (5 s cadence), so no readings were lost |
| Broker | `/etc/mosquitto/conf.d/weatherstation.conf` installed, mosquitto active |

### Details
- Installed `/etc/logrotate.d/weather-daemon` is identical to `deploy/daemon/logrotate-weather-daemon`
  (daily, rotate 30, delaycompress, notifempty, postrotate SIGUSR1). With `.log` non-empty
  again, the next daily run rotates it; the 431 MB `.log.1` shifts to `.log.2` and is compressed.
- The old daemon (PID 1359, up since 2026-11-04) printed the legacy `main.py` "GTK not
  available" banner on stop: harmless import-time noise from the retired code path.
- Rollback unit kept at `/etc/systemd/system/weather-daemon.service.pre-cutover`.

## 2026-12-05 — Daemon hardening for production cut-over

### Problem
Preparing the cut-over of production to `python -m station.daemon` turned up four
problems in the ingest path, all present in the deployed 2025-11-16 code:
1. **Log rotation silently broken.** `/etc/logrotate.d/weather-daemon` *is* installed
   (root-only; earlier TODO said it wasn't). On 2026-11-05 logrotate renamed the log and
   sent SIGUSR1; the daemon logged "Log file reopened successfully" but kept writing the
   renamed `.log.1` (417 MB now). The handler cleared `self.logger.handlers` (empty: the
   file handler is on the root logger) and re-called `logging.basicConfig()`, a no-op
   once root has handlers. The new `.log` stays empty, so `notifempty` blocks every later
   rotation.
2. **Log volume**: three INFO lines per weather message, two per flux message.
3. **Restarts lose readings**: random client id + clean session; the ESP32 publishes QoS 0.
4. **`database is locked` drops readings**: one 5 s attempt, then the reading is lost.

### Results

| Change | File | Verified by |
|---|---|---|
| Root logger via `WatchedFileHandler` + `basicConfig(force=True)`; SIGUSR1 sets a flag, main loop reopens | `station/daemon.py` | `test_log_follows_rotation`, `test_sigusr1_reopen_replaces_handlers`; live rename during smoke run |
| Per-message lines INFO → DEBUG (`-v` restores them); `--verbose` now works (basicConfig used to reset the level to INFO) | `station/daemon.py`, `mqtt_subscriber.py` | `test_per_message_logs_are_debug`; smoke run: 21 lines/20 s, all lifecycle/stats |
| `--client-id` → persistent session (`clean_session=False`), subscribe QoS 1; default stays random id + clean session | `station/mqtt_subscriber.py`, `daemon.py` | integration `test_persistent_session_queues_while_offline`; smoke run `session_present=True` on 2nd start |
| Insert retry: `timeout=10`, 3 attempts, 1 s/2 s backoff (worst case ~33 s, inside the 90 s MQTT keepalive limit); connections closed; counters in 5-min stats line | `station/database.py` | `test_insert_retries_through_lock`, `test_insert_gives_up_after_retries` |
| Shutdown no longer reconnects after SIGTERM (main loop ran one more reconnect check) | `station/daemon.py` | smoke run: no "attempting to reconnect" after stop |
| paho callbacks moved to `CallbackAPIVersion.VERSION2` (VERSION1 is deprecated) | `station/mqtt_subscriber.py` | all of the above |
| Unit: `-m station.daemon` via venv python, no `PYTHONPATH`; `MemoryLimit`→`MemoryMax`; dropped `StartLimit*` (ignored in `[Service]`; in `[Unit]` they would stop restarts after ~50 s of failures) | `deploy/daemon/weather-daemon.service` | `systemd-analyze verify` clean |
| Broker: `queue_qos0_messages true`, `max_queued_messages 5000` (~3.5 h) | `deploy/daemon/mosquitto-weatherstation.conf` | not installed yet (needs sudo) |

pytest: 12 passed (with `--run-integration`).

### Details
- ESP32 QoS measured with `mosquitto_sub -q 1 -F '%q'`: delivered QoS 0 at subscription
  QoS 1, so the publisher uses QoS 0. Mosquitto does not queue QoS 0 for offline
  persistent sessions by default, hence the broker setting. Alternative: QoS 1 in firmware.
- `queue_qos0_messages` is broker-wide (any `clean_session=false` client). Other clients'
  session flags could not be checked (`/var/log/mosquitto` is root-only).
- The fixed id `weatherstation-daemon` must be used by exactly one process. A second
  process with that id kicks the daemon off and receives its queued messages. Tests and
  smoke runs use unique ids and purge their sessions afterwards.
- The cut-over restart itself still loses readings (the old daemon has no persistent
  session); restarts after it should not.
- Code is staged at `/opt/weatherstation/src/station/` alongside the old flat files;
  production still runs `main.py --daemon` (PID 1359) until the unit is swapped.

### Usage
See `deploy/daemon/INSTALL.md` (cut-over, verify, rollback).

---

## 2026-12-05 — Migration to standard project layout

### Problem
About 60 files sat at the repo root (code, docs, PDFs, scripts, plots), unlike the
layout of the other recent projects (Diaspora_V2, expert_systems, promethius_manager).
The venv silently used about 400 system packages (`include-system-site-packages = true`),
which hid undeclared dependencies.

### Results

| Area | Before | After |
|---|---|---|
| Runtime code | flat at root | `station/`, `gui/`, `magnetics/`, `virtual_observatory/` (run with `python -m`) |
| Utilities | root scripts | `tools/` (Python), `scripts/` (shell) |
| Tests | `test_components.py` script | `tests/` pytest: 4 unit tests pass, 1 opt-in integration test (live broker) passes |
| Docs | ~20 root `.md` + PDFs | `docs/{plans,findings,runbooks,reference,papers,notes,archive}` |
| Deploy | `systemd/`, `logrotate/`, `deploy/systemd-user/` | `deploy/daemon/` (+ `INSTALL.md`), `deploy/gui/` |
| Legacy GTK stack | `main.py`, `weather_gui.py`, `run_gui.py`, `setup_gtk.sh` | `docs/archive/legacy/` |
| Venv | `venv/` (system site-packages) | `.venv/` isolated, built with `--require-hashes` from `requirements.lock` |
| Dependencies | pandas, scikit-learn undeclared | declared; `pandas>=2.0,<3` (code tested on 2.2.x) |
| Root | ~60 tracked files | 9 tracked files + 10 dirs (plus gitignored `data/`, `output/`) |

Commits: `f8ca2a0` (venv/deps), `18770af` (layout; 62 renames, so `git log --follow` works),
plus this log/TODO reorder. Branch `migrate/standard-layout`; rollback point: tag `pre-migration`.

**Verification:** all 17 package modules import; all 10 CLIs pass `python -m … --help`;
`tools/` and `tests/` byte-compile; all shell scripts pass `bash -n`; `station.daemon`
ran 15 s against a temp DB (3 weather + 3 flux rows, 0 errors); the GUI rendered headless
under Xvfb against a snapshot.

### Mapping (old → new)

| Old | New |
|---|---|
| `database.py`, `mqtt_subscriber.py`, `weather_daemon.py` | `station/database.py`, `station/mqtt_subscriber.py`, `station/daemon.py` |
| `weather_gui_tk.py`, `run_gui_tk.py` | `gui/app.py`, `gui/__main__.py` |
| `magnetic_flux_3d_plotter.py`, `magnetic_flux_comparison_plotter.py`, `magnetic_coordinate_calibrator.py`, `usgs_magnetic_importer.py` | `magnetics/{flux_3d_plotter,comparison_plotter,coordinate_calibrator,usgs_importer}.py` |
| `virtual_observatory_{plotter,polar_plotter}.py`, `create_/demo_virtual_observatory.py`, `example_fairbanks_alaska_virtual_observatory.py` | `virtual_observatory/{plotter,polar_plotter,create,demo,example_fairbanks}.py` |
| `palmer_validation_test.py`, `palmer_validation_simple.py`, `scientific_validation_test.py` | `tools/palmer_validation.py`, `tools/palmer_validation_simple.py`, `tools/scientific_validation.py` |
| `systemd/weather-daemon-production.service`, `logrotate/weather-daemon-production` | `deploy/daemon/weather-daemon.service`, `deploy/daemon/logrotate-weather-daemon` |

### Details
- **Production untouched.** `/opt/weatherstation` still runs its 2025-11-16 flat copy
  (`main.py --daemon`). The equivalent entry point is now `python -m station.daemon` with the
  same options; cut-over steps are in `deploy/daemon/INSTALL.md` and `TODO.md`.
- `deploy/daemon/test_logrotate.sh` previously ran `main.py --daemon` with no `--db`.
  Pointed at `station.daemon`, that would have started a second writer on the production DB,
  so it now uses a `mktemp` DB.
- `tests/conftest.py` patches `sqlite3.connect` to refuse the production DB path. This
  is enforced by `tests/test_isolation.py`, because every module defaults to that path.
- The GUI user units were re-linked in `~/.config/systemd/user/` to `deploy/gui/`
  (still enabled, `ExecStart … -m gui`).
- Ignored local clutter moved to `output/` (plots, CSV/PDF exports) and `data/` (dev DB,
  sample MQTT data, stale dev log/pid). An empty `workspace/` dir was removed.
- **Incident:** a pre-move baseline sweep imported `tools/gui_leak_harness.py`, which is a
  script that runs on import, against the live DB at 16:50:01. One weather insert was
  dropped (`database is locked`, total 27 today). Verification now byte-compiles `tools/`
  instead, and the harness gained `--db` so it can run on a snapshot.
- Old `venv/` is still on disk, unused; remove it once satisfied.

### Usage
```bash
source .venv/bin/activate
pytest [--run-integration]
python -m gui
python -m station.daemon --help
python tools/db_metrics.py --snapshot /path/snap.db
```

## 2026-12-05 — One-time frozen backup of production DB to pCloud

### Problem
The production DB (14 months of data) had no backup of any kind. It was a single copy on the
SMR disk `/dev/sdc`; the nightly local mirror covers only `~/projects` and lives on that same
disk, and the offsite job covers only allow-listed project trees.

### Results

| Item | Value |
|---|---|
| Freeze method | `SIGSTOP`/`SIGCONT` on `weather-daemon` (PID 1359, runs as `david`; no sudo needed) |
| Freeze window | 11:10:33.97 → 11:10:50.22 AKST (16.2 s), first attempt, no write in progress |
| Readings lost | **0**. Four weather readings plus flux sent during the freeze were buffered by TCP (MQTT keepalive 60 s) and stored on resume (ids 6952778–6952781, `created_at` 20:10:50) |
| Snapshot contents | weather_data through id 6952777, magnetic_flux_data through id 6952696, both 2026-12-05 20:10:30 UTC |
| Verification | sha256 live == copy, `integrity_check` ok, `zstd -t` ok, decompressed sha256 == original, `rclone check` 0 differences |
| Uncompressed | 1,386,127,360 B, sha256 `3c3b4146f39ed4433402e0ac0370ed9f469608a542fe4d200c31ac10eb33a465` |
| Compressed (`zstd -19`) | 240,793,985 B (5.8×), sha256 `3bf555250397b9cd78b00eea707e9200bc0c572a71eac97c6379a722e4cf766b`; 121 s to compress |
| Local copy | `~/backups/weatherstation/` (NVMe): `.db`, `.db.zst`, `SHA256SUMS` |
| Offsite | `pcloud:db_backups/weatherstation/` (`.db.zst` + `SHA256SUMS`); 272 s to upload |

### Details
- Freeze procedure: (1) `SIGSTOP`; (2) abort and retry if `weather_data.db-journal` exists;
  (3) open read-only with `timeout=0` and `BEGIN` to take a SHARED lock, proving no writer
  holds the DB; (4) copy from a warm page cache (0.48 s); (5) verify; (6) `SIGCONT` via a
  `trap`, so the daemon resumes even on failure. Stay well under ~90 s to avoid broker
  keepalive disconnect.
- The daemon subscribes with a non-persistent session (`mqtt.Client()` defaults, QoS 0).
  A real stop/start would lose all readings for the downtime.
- `pcloud:db_backups/` is not touched by the nightly `rclone sync` in `offsite-backup.sh`,
  so this copy persists. Recurring DB backups are still open (TODO).

### Usage
```bash
# Restore
rclone copy pcloud:db_backups/weatherstation/weather_data.2026-12-05.frozen.db.zst .
zstd -d weather_data.2026-12-05.frozen.db.zst && sha256sum -c SHA256SUMS
```

## 2026-12-05 — Production database audit

### Problem
Close review of the production DB (`/deepsink1/weatherstation/data/weather_data.db`):
storage, coverage, and data quality per sensor. Snapshot taken 2026-12-05 19:47 UTC.

### Results

**Storage** (1322 MiB, 4 KiB pages, freelist 0, integrity `ok`, growth ≈ 3.1 MiB/day ≈ 1.1 GiB/yr)

| Object | MiB | % of file |
|---|---|---|
| `weather_data` | 546 | 41 |
| `magnetic_flux_data` | 252 | 19 |
| `idx_weather_created` (TEXT) | 212 | 16 |
| `idx_flux_created` (TEXT) | 212 | 16 |
| `idx_weather_timestamp` | 98 | 7 |
| `usgs_*` (Oct 2025 test import: BOU 1561 rows, CMO 1446 rows) | <1 | 0 |

Indexes take 40% of the file. The two `created_at` TEXT indexes each cost as much as the
whole flux table. `idx_weather_timestamp` is used by the magnetic calibrator, comparison
plotter, and virtual observatory, so keep it.

**Coverage** (server `created_at`; 2025-10-03 → 2026-12-05)

| Metric | Value |
|---|---|
| Rows | weather 6,952,493 / flux 6,952,412 |
| Cadence | 5.0 s median (`sample_interval` = 5000 ms, 88%) |
| Gaps > 60 s | 76, totalling 619 h → **94.0% uptime** |
| Largest gaps | 2025-10-16 +284 h, 2025-12-07 +204 h, 2025-11-10 +53 h, 2025-10-08 +25 h, 2026-01-28 +12 h |
| Flux vs weather gaps | identical, so outages are system-wide (power/network/broker/daemon), not per-sensor |
| Device reboots (counter resets) | 28 anemometer, 22 rain, roughly twice a month |
| Spikes (consecutive Δt ≤ 10 s) | temperature 1, pressure 0, humidity 0; signals are clean |

**Data-quality findings**

| # | Finding | Extent | Evidence |
|---|---|---|---|
| 1 | **Device clock not set (epoch 1970)**: ESP32 boots without NTP and stamps seconds since boot, never resyncs | **811,012 rows (11.7%)** in 4 episodes: 2026-02-03→21, 05-12→15, 09-15→21, 10-29→11-19 | `timestamp` 80…1.5e6 increasing ~86400/day; `created_at` correct |
| 2 | **Temperature sensor solar heating** | 282,779 rows > 45 °C (max 74.9 °C), only 17–00 UTC, Mar–Oct | mean irradiance 24.5k when T > 45 vs 2.9k overall; 23,110 of those rows have RH = 0 |
| 3 | **Irradiance saturates** at 27306.25 (= 65535/2.4; light-sensor full scale, units ≈ lux) | 263,741 rows (3.8%), midday, Mar–Sep | night floor 0.833333 = 2/2.4 (2.8 M rows) |
| 4 | **Humidity never exceeds 80%** (p99 73%) | 198 rows ≥ 79% | implausible outdoors in AK; possibly enclosure/heating (see #2) or calibration. Also a 3.8 h run of RH = 0.0 on 2026-06-04 |
| 5 | **Wind direction is raw ADC (10-bit)**, not degrees | all rows; ~11 clusters (94/96, 194, 255, 300, 482, 625, 655, 819, 921, 984…) | GUI plots it as degrees with `ylim(0, 360)`, so most points fall off-chart |
| 6 | **Magnetometer \|B\| ≈ 116 µT** (median, 9.174e-8 T/LSb) vs ~57 µT expected near CMO | all rows; no saturation (x 771…1278, y −623…−433, z −378…−246) | ≈2× high; check scale/gain, possible QMC5883L variant, or local steel/wiring |

### Details

- **Snapshot method.** The DB uses rollback-journal mode on an SMR disk (Seagate
  ST8000AS0002) with ext3. A cold `cp` took 282 s (4.9 MB/s) and produced a torn copy,
  because the daemon kept writing during the copy. Working method: warm the page cache,
  then use the SQLite backup API in one step (`src.backup(dst, pages=-1)`) from a
  `mode=ro` connection. That took 1.7 s, under the daemon's 5 s busy timeout, with no lock
  errors.
- **Lock errors.** The daemon logged 26 `database is locked` insert failures, all on
  2026-12-05 10:20–10:32 while this session was querying the live DB and running the
  GUI/harness. Zero in earlier logs. Those readings are lost: the subscriber logs and drops.
- **Log rotation broken.** The daemon still writes to `weather_daemon.log.1` (417 MB since
  2026-11-04); `weather_daemon.log` is empty. Logrotate renames the file but the daemon
  keeps its old file handle, so it needs `copytruncate` or a reopen on SIGHUP. Every
  message is logged at INFO.
- **Deployment drift.** Production runs `/opt/weatherstation/src/main.py` (deployed
  2025-11-16), not the repo. `database.py` and `mqtt_subscriber.py` differ from the repo
  only in default DB paths.
- First-pass metrics ordered by `timestamp` produced spurious spikes (575k temperature,
  690k pressure) and counter resets (~370k), because the epoch-1970 rows sort first and the
  later stretches overlap. All time-ordered metrics were redone by `id`/`created_at`.
  Any code that orders or filters by `timestamp` is affected by finding #1.

### Usage

```bash
# Safe consistent snapshot (no long lock on the live DB)
cat /deepsink1/weatherstation/data/weather_data.db > /dev/null   # warm page cache
python3 -c 'import sqlite3; s=sqlite3.connect("file:/deepsink1/weatherstation/data/weather_data.db?mode=ro",uri=True,timeout=10); s.backup(sqlite3.connect("/path/snap.db"),pages=-1)'
```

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
