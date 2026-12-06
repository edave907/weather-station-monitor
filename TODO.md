# TODO

Open work items. Source/evidence for the GUI items: `ENGINEERING_LOG.md` 2026-12-05
and `RCA_2026-05-12_weather_gui_runaway_cpu_and_memory.md`.

## GUI memory leak / CPU (weather_gui_tk.py)

Root cause confirmed 2026-12-05: the threaded refresh path leaks (~22 KB/refresh);
the same chart code run on the Tk main thread is flat. Not matplotlib, cache, or SQLite.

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
- [ ] **Verify** with the leak harness (threaded mode must go flat like sync mode), then
      a multi-hour RSS run under `weather_gui.service`.

## Database (database.py / production DB)

- [ ] Wrap connections in `contextlib.closing(sqlite3.connect(...))` —
      `with sqlite3.connect()` commits/rolls back but never closes.
- [ ] Add `timeout=10` to `sqlite3.connect()`; GUI reads hit `database is locked`
      while the daemon writes (seen twice on 2026-12-05).
- [ ] Consider `PRAGMA journal_mode=WAL` on the production DB (currently `delete`).
      Persistent change affecting weather-daemon; creates `-wal`/`-shm` sidecars.

## Data quality (from DB audit, ENGINEERING_LOG.md 2026-12-05)

- [ ] **ESP32 NTP:** retry SNTP after boot / refuse to publish until synced. 811k rows
      (11.7%) carry epoch-1970 `timestamp`. Backfill option: for those rows set
      `timestamp = strftime('%s', created_at)` (server time is correct, ~±5 s).
- [ ] **Temperature radiation shield:** readings to 74.9 °C under sun (283k rows > 45 °C).
      Consider flagging or excluding T > 45 °C when irradiance is high.
- [ ] **Irradiance range:** saturates at 27306.25 (sensor full scale). Lower the
      sensor's measurement-time/gain setting. Confirm units (lux?) and label the GUI.
- [ ] **Humidity:** never > 80% outdoors; check sensor placement/calibration.
- [ ] **Wind direction:** raw ADC values; map clusters to 16 compass points (firmware or
      GUI). The GUI currently plots raw values as degrees with ylim 0–360.
- [ ] **Magnetometer scale:** |B| ≈ 116 µT vs ~57 µT expected; verify chip/gain/scale
      against CMO.

## Daemon / ops

- [ ] **Recurring DB backup.** A one-time copy exists at `pcloud:db_backups/weatherstation/` (2026-12-05).
      Automate nightly or weekly using the SIGSTOP freeze or a warm-cache backup-API snapshot, then zstd and upload.
- [ ] MQTT: use a persistent session (fixed client_id, `clean_session=False`, QoS 1) so restarts do not drop readings.

- [ ] Fix log rotation: the daemon writes to `weather_daemon.log.1` after rotation
      (`copytruncate` or reopen on SIGHUP); lower per-message logging from INFO to DEBUG.
- [ ] On insert failure (`database is locked`), retry instead of dropping the reading.
- [ ] Production runs a 2025-11-16 copy at `/opt/weatherstation/src`; define a deploy step
      from the repo.
- [ ] Storage: `created_at` TEXT indexes are 212 MiB each (40% of file is indexes).
      Consider querying by integer `timestamp` once the 1970 rows are backfilled.

## GUI service management (deploy/systemd-user/)

- [ ] Decide: always-on vs on-demand. Currently `weather_gui.service` is enabled
      (auto-start at login) and the 04:00 timer does `systemctl --user restart`, which
      relaunches the GUI even if the user closed it. On-demand option: disable the
      service and change the restart unit to `try-restart`.
