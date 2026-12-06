# TODO — Weather Station

Active work items, newest at top. When an item lands, move it under `## Done` at the
bottom with the closing commit SHA, or remove it if the engineering log covers it.
Evidence for most items: `ENGINEERING_LOG.md` 2026-12-05 entries and
`docs/findings/RCA_2026-05-12_weather_gui_runaway_cpu_and_memory.md`.

---

## Migration follow-ups — filed 2026-12-05

- [ ] **Run the production cut-over (sudo).** Code `6388653` is staged in
      `/opt/weatherstation/src/station/` and smoke-tested with the production venv. Remaining:
      the root-only steps in `deploy/daemon/INSTALL.md` (record the logrotate config, install the
      broker conf and restart mosquitto, install the unit, restart), then verify. After 24 h,
      archive the old flat files in `/opt/weatherstation/src`.
- [ ] Check other MQTT clients before relying on `queue_qos0_messages` (broker-wide; affects
      any `clean_session=false` client). Alternative: publish at QoS 1 in the ESP32 firmware.
- [ ] **Centralise paths.** Calibration and config files are resolved relative to the cwd
      (`weather_station_calibration.json`, `config/...`), so tools must run from the repo root.
      `virtual_observatory/virtual_station_predictor.py` reads `../weather_station_calibration.json`,
      which never resolves from the root and silently falls back to built-in defaults.
- [ ] **Logrotate config**: `/etc/logrotate.d/weather-daemon` is installed but root-only.
      Compare it with `deploy/daemon/logrotate-weather-daemon` and decide on retention. The
      417 MB `.log.1` is compressed on the first rotation after the cut-over.

## Daemon / ops — filed 2026-12-05

- [ ] **Recurring DB backup.** A one-time copy exists at `pcloud:db_backups/weatherstation/`.
      Automate nightly or weekly: SIGSTOP freeze or warm-cache backup-API snapshot, then zstd and upload.
- [ ] Storage: `created_at` TEXT indexes are 212 MiB each (40% of file is indexes).
      Consider querying by integer `timestamp` once the 1970 rows are backfilled.

## Data quality — filed 2026-12-05 (DB audit)

- [ ] **ESP32 NTP:** retry SNTP after boot, or refuse to publish until synced. 811k rows
      (11.7%) carry epoch-1970 `timestamp`. Backfill option: for those rows set
      `timestamp = strftime('%s', created_at)` (server time is correct to about ±5 s).
- [ ] **Temperature radiation shield:** readings reach 74.9 °C under sun (283k rows > 45 °C).
      Consider flagging or excluding T > 45 °C when irradiance is high.
- [ ] **Irradiance range:** saturates at 27306.25 (sensor full scale). Lower the
      sensor's measurement-time/gain setting. Confirm units (lux?) and label the GUI.
- [ ] **Humidity:** never > 80% outdoors; check sensor placement/calibration.
- [ ] **Wind direction:** raw ADC values; map clusters to 16 compass points (firmware or
      GUI). The GUI currently plots raw values as degrees with ylim 0–360.
- [ ] **Magnetometer scale:** |B| ≈ 116 µT vs ~57 µT expected; verify chip/gain/scale
      against CMO.

## GUI memory leak / CPU (gui/app.py) — filed 2026-12-05

Root cause confirmed: the threaded refresh path leaks (~25 KB/refresh); the same chart
code run on the Tk main thread is flat. Not matplotlib, cache, or SQLite.

- [ ] **Move all Tk + matplotlib work to the main thread.** Worker thread does only DB
      queries and data processing (no Tk, no matplotlib), hands results to the main
      thread via `queue.Queue` polled with `root.after()`. Currently
      `refresh_charts_background()` (`:898`) runs `refresh_charts()` on a new thread
      that mutates `self.fig` while the main thread runs `tight_layout()`/`draw()`.
- [ ] **Single-flight refresh guard.** Skip/coalesce a refresh if one is in progress
      (today every refresh spawns a new thread, unbounded overlap; RCA saw 19 threads).
- [ ] **Remove Tk calls from non-main threads.** `time_range_var.get()` (`:1155`),
      `auto_refresh_var.get()` (`:1192`), `root.after()` from workers (`:902`, `:908`,
      `:1172`, `:1198`). Replace `auto_refresh_worker` thread with a main-thread
      `root.after(30000, ...)` timer.
- [ ] **Drop `root.update()` in `refresh_data()`** (`:883`) — re-enters the event loop.
- [ ] **O(N log N) flux alignment.** `process_magnetic_flux_data` (`:515`) is an O(N×M)
      nearest-neighbour scan (~1 s CPU per refresh at 24 h / 7 d ranges). Sort flux
      timestamps once + `bisect`; keep the ≤10 s match rule. Skip entirely when no
      Magnetic Flux chart is selected.
- [ ] Minor: chart cache key includes `datetime.now()` so it never hits on auto-refresh;
      unreachable `elif estimated_points > max_points * 2` branch (`:1015`).
- [ ] **Verify** with `tools/gui_leak_harness.py --db <snapshot>` (threaded mode must go
      flat like sync mode), then a multi-hour RSS run under `weather_gui.service`.

## Database access (station/database.py) — filed 2026-12-05

- [ ] Wrap connections in `contextlib.closing(sqlite3.connect(...))`;
      `with sqlite3.connect()` commits/rolls back but never closes.
- [ ] Add `timeout=10` to `sqlite3.connect()`; GUI reads hit `database is locked`
      while the daemon writes.
- [ ] Consider `PRAGMA journal_mode=WAL` on the production DB (currently `delete`).
      Persistent change affecting weather-daemon; creates `-wal`/`-shm` sidecars.

## GUI service management (deploy/gui/) — filed 2026-12-05

- [ ] Decide: always-on vs on-demand. Currently `weather_gui.service` is enabled
      (auto-start at login) and the 04:00 timer does `systemctl --user restart`, which
      relaunches the GUI even if the user closed it. On-demand option: disable the
      service and change the restart unit to `try-restart`.

---

## Done

- 2026-12-05 — Daemon: log rotation fix (WatchedFileHandler), per-message logs to DEBUG, persistent MQTT session (`--client-id`), retry on `database is locked`, no reconnect after SIGTERM, unit cleanup. Live after the cut-over. `6388653`
- 2026-12-05 — Migrated to the standard project layout (domain packages; tools/tests/docs/deploy). `18770af`
- 2026-12-05 — Isolated `.venv` from hashed lock; declared missing pandas/scikit-learn. `f8ca2a0`
- 2026-12-05 — One-time frozen DB backup to `pcloud:db_backups/weatherstation/`; GitHub push + `pre-migration` tag. `bfedc9f`
- 2026-12-05 — GUI operational guard: systemd user units with `MemoryMax=2G` + nightly restart. `360d12d`
- 2026-12-05 — Repo cleanup, RCA + lockfile committed, generated outputs ignored. `0ce2259`
