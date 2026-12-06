# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Weather station monitoring system that collects sensor data via MQTT, stores it in SQLite, and provides visualization through a Tkinter GUI. Sensors include weather meters (temperature, humidity, pressure, irradiance, wind, rain) and an HMC5883L magnetometer.

Project history: `ENGINEERING_LOG.md` (newest first). Open work: `TODO.md` (newest first, `## Done` at bottom).

## Architecture

```
┌─────────────────┐   MQTT    ┌───────────────────────┐  SQLite  ┌──────────────────┐
│  ESP32 Sensors  │──────────>│  station.daemon       │─────────>│  weather_data.db │
│  (weathermeters,│           │  (mqtt_subscriber +   │          └────────┬─────────┘
│   magnetometer) │           │   database)           │                   │ reads
└─────────────────┘           └───────────────────────┘                   ▼
                                                         ┌────────────────────────────┐
                                                         │ gui (Tkinter + matplotlib) │
                                                         │ magnetics, virtual_obs.    │
                                                         └────────────────────────────┘
```

**Layout** (flat repo, domain packages; run everything from the repo root with `python -m`):
- `station/` - `database.py` (SQLite interface), `mqtt_subscriber.py` (topic `backacres/house/weatherstation/#`), `daemon.py` (signals, logging, PID file)
- `gui/` - `app.py` Tkinter GUI (read-only, calibration UI); `python -m gui`
- `magnetics/` - `flux_3d_plotter`, `comparison_plotter` (vs USGS), `coordinate_calibrator`, `usgs_importer`
- `virtual_observatory/` - spatial interpolation from USGS/INTERMAGNET stations, plotters
- `tools/` - `db_metrics.py`, `gui_leak_harness.py`, validation runners (run as `python tools/x.py`)
- `tests/` - pytest; `conftest.py` blocks the production DB and runs each test in a tmp cwd
- `deploy/daemon/` (production unit, logrotate, INSTALL.md), `deploy/gui/` (systemd user units)
- `docs/` - `plans/ findings/ runbooks/ reference/ papers/ notes/ archive/`; `data/`, `output/` are gitignored

## Common Commands

```bash
source .venv/bin/activate          # isolated venv; rebuild: pip install --require-hashes -r requirements.lock
pytest                             # add --run-integration for the live-broker test
python -m gui [--db PATH]
python -m magnetics.flux_3d_plotter --hours 24 --plots polar
python tools/db_metrics.py --snapshot /path/snap.db

# Production daemon (system service; deployed copy in /opt/weatherstation, NOT this repo)
sudo systemctl status weather-daemon
tail -f /opt/weatherstation/logs/weather_daemon.log
# GUI (systemd user service)
systemctl --user start weather_gui

mosquitto_sub -v -t 'backacres/house/weatherstation/#'
```

## Production DB safety

- Live DB: `/deepsink1/weatherstation/data/weather_data.db`, rollback-journal mode, SMR disk, ext3.
  `weather-daemon` inserts every ~2.5 s with a 5 s busy timeout and **drops the reading** on
  `database is locked`. Long reads, scans and test runs against the live file cost data.
- For analysis, take a snapshot: warm the page cache, then `sqlite3` backup API in one step
  (`tools/db_metrics.py --snapshot`). Never `cp` the live file (torn copy).
- Never start a second `station.daemon` on the production DB; always pass `--db` to a scratch file.
- Never use MQTT client id `weatherstation-daemon` outside production: it would take over the
  daemon's persistent session and its queued readings. Omit `--client-id` (random, clean session).
- Do not import `tools/` scripts to "check" them (they run on import); use `py_compile`.
- Freezing the daemon (`kill -STOP`/`-CONT`, runs as `david`) for <60 s loses no readings
  (TCP buffers them within the MQTT keepalive); `systemctl stop` loses every reading while down.

## Database

**All times stored in UTC:**
- `timestamp` - device Unix epoch. **Unreliable**: ~11.7% of rows are 1970-epoch (ESP32 booted without NTP).
- `created_at` - server receive time, ISO string (UTC, no TZ marker). Prefer it for ordering and ranges.

**Timezone handling pattern:**
```python
from datetime import datetime, timezone, timedelta

# Query with UTC times
end_utc = datetime.now(timezone.utc).replace(tzinfo=None)
start_utc = end_utc - timedelta(hours=1)
# Use in WHERE created_at BETWEEN ? AND ?

# Display: Unix timestamp to local time
local_time = datetime.fromtimestamp(row[0])  # Automatic UTC->local

# Display: created_at (UTC string) to local time
utc_time = datetime.fromisoformat(created_at_str).replace(tzinfo=timezone.utc)
local_time = utc_time.astimezone().replace(tzinfo=None)
```

See `docs/findings/TIMEZONE_BUG_LESSONS_LEARNED.md` for detailed analysis.

## Calibration

Sensor calibrations stored in `weather_station_calibration.json` (repo root, gitignored, cwd-relative), shared between GUI and plotters. Reference copies in `config/`.

**HMC5883L magnetometer:**
- Scale: 9.174×10⁻⁸ T/LSb (from 1090 LSb/Gauss per Honeywell datasheet)
- Raw values in LSb → converted to Tesla (displayed as μT)

## MQTT Topics

- `backacres/house/weatherstation/weathermeters/` - Weather data (JSON with utc, temperature, humidity, pressure, irradiance, winddirectionsensor, raingaugecount, anemometercount)
- `backacres/house/weatherstation/magneticfluxsensor/` - Magnetic flux (JSON with x, y, z in raw LSb)

## Virtual Observatory

The `virtual_observatory/` package provides spatial interpolation to create synthetic observatory data by combining local measurements with USGS/INTERMAGNET reference stations. Used for validation against known geomagnetic observatories.
