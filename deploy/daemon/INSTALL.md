# weather-daemon — production install

## Current state (as of 2026-12-05)

| Item | Location |
|---|---|
| Unit | `/etc/systemd/system/weather-daemon.service` (copy of `weather-daemon.service` here) |
| Code | `/opt/weatherstation/src/` — **frozen copy deployed 2025-11-16**, pre-migration flat layout; runs `main.py --daemon` |
| Venv | `/opt/weatherstation/venv` (Python 3.12, isolated, runtime deps only) |
| DB | `/deepsink1/weatherstation/data/weather_data.db` |
| Logs | `/opt/weatherstation/logs/weather_daemon.log` |
| PID | `/opt/weatherstation/run/weather_daemon.pid` |
| Config | `/opt/weatherstation/config/weather_station_calibration.json` |

The repo no longer contains `main.py` (archived in `docs/archive/legacy/`); its `--daemon`
path is equivalent to `python -m station.daemon` with the same options
(`--host --port --db --log --pid --silent -v`).

## Cut-over to the package layout (not done yet; see TODO.md)

1. Copy `station/` into `/opt/weatherstation/src/`.
2. Change the unit's `ExecStart` to
   `… /opt/weatherstation/venv/bin/python -m station.daemon --silent --db … --log … --pid …`
   with `WorkingDirectory=/opt/weatherstation/src`.
3. `sudo systemctl daemon-reload && sudo systemctl restart weather-daemon`. The restart
   drops readings for its duration (non-persistent MQTT session).
4. Verify that new rows are arriving and the log has no ERROR lines.

## Log rotation

`logrotate-weather-daemon` sends `SIGUSR1`; the daemon reopens its log. Installer:
`setup_logrotate.sh`; smoke test: `test_logrotate.sh` (uses a temp DB). Today the
daemon still writes to `weather_daemon.log.1` after rotation and nothing is
installed under `/etc/logrotate.d/` — open item in TODO.md.
