1. This project is very experimental, incomplete, and doesn't work correctly a lot of the time.  caveat emptor!
2. The legacy GTK GUI and console mode were retired (see `docs/archive/legacy/`). Use the Tkinter GUI.

# Weather Station Monitor

A Python application that subscribes to MQTT weather data, stores it in a SQLite database, and displays it in a Tkinter GUI, with magnetometer and virtual-observatory analysis tools.

## Features

- **MQTT Integration**: Subscribes to weather station topics on localhost
- **Database Storage**: Stores weather and magnetic flux sensor data in SQLite
- **Real-time Display**: Shows current weather conditions with automatic updates
- **Tkinter GUI**: charts, historical ranges, calibration UI
- **Flexible Configuration**: Configurable MQTT broker and database settings

## Quick Start

All commands run from the repo root (modules use `python -m`; `config/` and
`weather_station_calibration.json` are resolved relative to the working directory).

```bash
# Environment (isolated venv, hashed lock)
python3.12 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements.lock
.venv/bin/pip install -r requirements-dev.txt      # pytest, py-spy
source .venv/bin/activate                            # or direnv via .envrc

# GUI
python -m gui                                        # production DB (read-only)
python -m gui --db /path/to/weather.db

# Tests (temp DBs; the production DB is blocked by tests/conftest.py)
pytest
pytest --run-integration                             # + live MQTT broker test
```

## Tkinter GUI

**Features:**
- Real-time weather data display
- Interactive charts (temperature, humidity, pressure)
- Auto-refresh every 30 seconds
- Quick time ranges (30min to 7 days)
- **Custom date/time range picker** - view any historical period
- Date picker with calendar widget
- Smart chart formatting for different time spans
- Database statistics
- Completely decoupled from backend

Managed as a systemd user service (`deploy/gui/`): `systemctl --user start weather_gui`.

Desktop/menu launcher (XFCE, *Science* menu): `deploy/gui/weather-station.desktop` runs
`scripts/gui-launch.sh`, which starts the service or raises the window if it is already open.
Install:

```bash
for d in ~/.local/share/applications ~/Desktop; do install -m755 deploy/gui/weather-station.desktop $d/; done
gio set -t string ~/Desktop/weather-station.desktop metadata::xfce-exe-checksum \
    "$(sha256sum ~/Desktop/weather-station.desktop | cut -d' ' -f1)"   # mark trusted in xfdesktop
```

## Historical Data Analysis

The Tkinter GUI includes powerful date range selection for viewing historical data with **performance optimizations**:

### Quick Ranges
- 30 Minutes, 1 Hour, 6 Hours, 24 Hours, 7 Days
- Perfect for recent data analysis

### Custom Date Ranges
- **Calendar date picker** for easy date selection
- **Time specification** (HH:MM format) for precise ranges
- **Flexible periods** - view any time span from minutes to months
- **Smart formatting** - charts automatically adapt to time span
- **Validation** - prevents invalid date ranges

### Daemon

The collector daemon is `station/daemon.py`:

```bash
python -m station.daemon --help
# Foreground test against a scratch DB (never point a second writer at production)
python -m station.daemon --db /tmp/test.db --log /tmp/d.log --pid /tmp/d.pid
```

`--client-id NAME` turns on a persistent MQTT session, so the broker queues readings while
the daemon is down. Production uses `weatherstation-daemon`; never reuse that id elsewhere.
Per-message log lines are DEBUG (`-v` to see them).

**Production** runs as the system service `weather-daemon` from a deployed copy in
`/opt/weatherstation` (see `deploy/daemon/INSTALL.md`):

```bash
sudo systemctl status weather-daemon
journalctl -u weather-daemon -f
tail -f /opt/weatherstation/logs/weather_daemon.log
```

### Daemon Features

- **Silent Operation**: No display output, only file logging
- **Automatic Reconnection**: Handles MQTT connection failures
- **Statistics Logging**: Periodic status reports every 5 minutes
- **Graceful Shutdown**: Proper cleanup on SIGTERM/SIGINT
- **Log Rotation**: follows logrotate's rename automatically (WatchedFileHandler); SIGUSR1 also reopens
- **Lock retry**: inserts retry for ~30 s when a reader holds the DB lock
- **PID Management**: Creates PID file for process management

## Data Sources

The application subscribes to these MQTT topics:

- `backacres/house/weatherstation/weathermeters/` - Weather sensor data
- `backacres/house/weatherstation/magneticfluxsensor/` - Magnetic field measurements

### Weather Data Format
```json
{
  "utc": 1759479845,
  "sampleinterval": 5000,
  "temperature": 5.22,
  "humidity": 61.5,
  "pressure": 1004.94,
  "irradiance": 0.83,
  "winddirectionsensor": 96,
  "raingaugecount": 170,
  "anemometercount": 1047952
}
```

### Magnetic Flux Data Format
```json
{
  "x": 1115,
  "y": -558,
  "z": -305
}
```

## File Structure

```
station/              ingest: database.py, mqtt_subscriber.py, daemon.py
gui/                  Tkinter GUI (python -m gui)
magnetics/            3D/polar flux plots, USGS comparison, coordinate calibrator, USGS importer
virtual_observatory/  spatial interpolation of USGS observatories + plotters (README.md inside)
tools/                db_metrics.py, gui_leak_harness.py, validation runners
scripts/              example shell scripts, weathersub.sh
tests/                pytest; conftest.py isolates tests from the production DB
config/               virtual-observatory and calibration JSON
deploy/daemon/        production systemd unit, logrotate, INSTALL.md
deploy/gui/           systemd user units for the GUI (MemoryMax, nightly restart)
docs/                 plans/, findings/, runbooks/, reference/, papers/, notes/, archive/
data/, output/        local, gitignored (dev DBs, plots, exports)
```

Project history: `ENGINEERING_LOG.md`. Open work: `TODO.md`.

## Requirements

- Python 3.12
- MQTT broker on localhost (Mosquitto)
- Tk (`python3-tk`) for the GUI; `xvfb-run` for headless GUI tools

## Measurement Standards and Units

This project adheres to **NIST Special Publication 330** (The International System of Units - SI) for all measurement units and calibrations.

### SI Base Units Used

| Measurement | SI Unit | Symbol | Notes |
|-------------|---------|--------|-------|
| **Temperature** | Kelvin | K | Displayed as Celsius (°C) for user convenience |
| **Time** | Second | s | Used for all time intervals and calculations |
| **Length** | Meter | m | For wind speed calculations (m/s) |
| **Mass** | Kilogram | kg | For pressure calculations via Pascal (kg⋅m⁻¹⋅s⁻²) |

### Derived SI Units

| Measurement | SI Unit | Symbol | Formula | Display Units |
|-------------|---------|--------|---------|---------------|
| **Wind Speed** | Meter per second | m/s | m⋅s⁻¹ | m/s or km/h (3.6 × m/s) |
| **Pressure** | Pascal | Pa | kg⋅m⁻¹⋅s⁻² | hPa (hectopascal) |
| **Magnetic Flux Density** | Tesla | T | kg⋅s⁻²⋅A⁻¹ | μT (microtesla) for earth field |

### Calibration Standards

All sensor calibration functions convert raw sensor readings to proper SI units:

- **Anemometer**: Calibration converts count deltas to meters per second (m/s)
- **Pressure Sensor**: Calibration ensures readings are in Pascal (Pa)
- **Temperature Sensor**: Calibration provides Kelvin (K), displayed as Celsius
- **HMC5883L Magnetometer**: Calibration converts raw LSb values to Tesla (T)
  - **Scale Factor**: 9.174×10⁻⁸ T/LSb (based on Honeywell datasheet: 1090 LSb/Gauss)
  - **Datasheet Compliance**: Values derived from official HMC5883L specifications
  - **3-Axis Calibration**: Independent scale and offset values for X, Y, Z components
- **Rain Gauge**: Calibration converts counts to millimeters (mm) of precipitation

### Calibration Persistence

Sensor calibrations are automatically saved to `weather_station_calibration.json` and persist across application restarts. The file contains:

- **Metadata**: Version, creation date, and description
- **Calibration Values**: All sensor calibration parameters in SI units
- **Automatic Backup**: Values are saved each time calibrations are updated
- **Cross-tool Integration**: Same calibration file used by GUI and 3D plotter

**Calibration Window Features:**
- **Resizable Interface**: 700px width accommodates all magnetic flux parameters
- **Organized Layout**: Grouped scale factors and offset values for easy editing
- **Real-time Validation**: Input validation prevents invalid calibration values
- **Help Text**: Datasheet references and default values displayed

If the calibration file is missing or corrupted, the application automatically uses safe default values based on sensor datasheets.

**Reference**: NIST Special Publication 330 (2019 Edition)
**Standard**: International System of Units (SI) as adopted by the 26th General Conference on Weights and Measures (2018)

## Troubleshooting

**MQTT Connection Failed**:
- Ensure Mosquitto broker is running: `sudo systemctl start mosquitto`
- Check firewall settings
- Verify broker host/port settings

**GTK Not Available**:
- The application automatically falls back to console mode
- Install system GTK packages as shown above

**Database Errors**:
- Check file permissions in the working directory
- Ensure sufficient disk space
