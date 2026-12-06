# weather-daemon — production install

## Layout

| Item | Location |
|---|---|
| Unit | `/etc/systemd/system/weather-daemon.service` (source: `weather-daemon.service` here) |
| Code | `/opt/weatherstation/src/station/` (copy of repo `station/`; run as `python -m station.daemon`) |
| Venv | `/opt/weatherstation/venv` (Python 3.12, isolated; needs only `paho-mqtt`) |
| DB | `/deepsink1/weatherstation/data/weather_data.db` |
| Logs | `/opt/weatherstation/logs/weather_daemon.log` (rotated by `/etc/logrotate.d/weather-daemon`) |
| PID | `/opt/weatherstation/run/weather_daemon.pid` |
| Broker | `/etc/mosquitto/conf.d/weatherstation.conf` (source: `mosquitto-weatherstation.conf` here) |

Cut-over from the 2025-11-16 flat copy (`main.py --daemon`) done 2026-12-06; the old
files stay in `/opt/weatherstation/src` until the cleanup step below.

## Deploying code changes

```bash
rsync -a --delete --exclude __pycache__ ~/projects/weatherstation/station/ /opt/weatherstation/src/station/
# smoke test against a scratch DB with a UNIQUE client id (never weatherstation-daemon)
cd /opt/weatherstation/src && timeout 20 /opt/weatherstation/venv/bin/python -m station.daemon \
    --silent --db /tmp/cut.db --log /tmp/cut.log --pid /tmp/cut.pid
sudo systemctl restart weather-daemon
```

## Cut-over to `station.daemon` (one-time, done 2026-12-06)

Code is already staged (step 1 of "Deploying code changes"). As root:

```bash
# 0. Record the installed logrotate config (root-only) for the engineering log
sudo cat /etc/logrotate.d/weather-daemon

# 1. Broker: queue QoS 0 messages for persistent sessions (restart drops all clients for ~1 s)
sudo install -m644 ~/projects/weatherstation/deploy/daemon/mosquitto-weatherstation.conf \
    /etc/mosquitto/conf.d/weatherstation.conf
sudo systemctl restart mosquitto && systemctl is-active mosquitto

# 2. Unit: keep the old one for rollback, install the new one
sudo cp /etc/systemd/system/weather-daemon.service /etc/systemd/system/weather-daemon.service.pre-cutover
sudo install -m644 ~/projects/weatherstation/deploy/daemon/weather-daemon.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl restart weather-daemon
```

The restart in step 2 loses the readings that arrive while the daemon is down (the old
daemon had no persistent session); later restarts are covered by the broker queue.

### Verify

```bash
systemctl status weather-daemon            # active; command line shows -m station.daemon
tail -5 /opt/weatherstation/logs/weather_daemon.log   # "persistent=True", "Subscribed ... (qos 1)"
ls -l /opt/weatherstation/logs/            # weather_daemon.log.1 has stopped growing
sqlite3 'file:/deepsink1/weatherstation/data/weather_data.db?mode=ro' \
    'select max(id), max(created_at) from weather_data'   # created_at within a few seconds (UTC)
journalctl -u weather-daemon --since '-5 min'              # no tracebacks
```

Queue test (optional): `sudo systemctl restart weather-daemon`; the log shows
`session_present=True` and the row count has no gap across the restart.

### Rollback

```bash
sudo cp /etc/systemd/system/weather-daemon.service.pre-cutover /etc/systemd/system/weather-daemon.service
sudo systemctl daemon-reload && sudo systemctl restart weather-daemon
# broker setting is harmless to leave; to revert: sudo rm /etc/mosquitto/conf.d/weatherstation.conf && sudo systemctl restart mosquitto
```

### Cleanup (after 24 h of normal running)

```bash
cd /opt/weatherstation/src && tar czf ../src-2025-11-16.tgz *.py __pycache__ && rm *.py && rm -r __pycache__
sudo rm /etc/systemd/system/weather-daemon.service.pre-cutover
```

## Rules

- One process per MQTT client id. `weatherstation-daemon` belongs to production; a second
  process using it takes over the connection and the queued messages.
- Never point a second daemon at the production DB.

## Log rotation

Installed config: `/etc/logrotate.d/weather-daemon` (root-only; identical to
`logrotate-weather-daemon` here, checked 2026-12-06). Since the cut-over the daemon uses `WatchedFileHandler`,
which follows the rename by itself; the postrotate `SIGUSR1` is still handled (reopen in the
main loop). Before the cut-over the reopen was broken and the daemon kept writing `.log.1`.
