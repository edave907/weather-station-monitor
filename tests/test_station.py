"""Tests for the ingest path: lock retry, log rotation, logging levels, persistent MQTT session."""
import json
import logging
import os
import sqlite3
import threading
import time
import uuid

import pytest

import station.database as database
from station.database import WeatherDatabase

WEATHER = {"utc": 1759479845, "sampleinterval": 5000, "temperature": 5.2, "humidity": 61.5,
           "pressure": 1004.9, "irradiance": 0.8, "winddirectionsensor": 96,
           "raingaugecount": 170, "anemometercount": 1047952}


@pytest.fixture(autouse=True)
def _restore_root_logging():
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    yield
    for h in root.handlers[:]:
        if h not in saved[0]:
            h.close()
    root.handlers[:], root.level = saved


def count(db, table="weather_data"):
    with sqlite3.connect(db) as c:
        return c.execute(f"select count(*) from {table}").fetchone()[0]


def hold_lock(db, seconds):
    """Hold an exclusive lock (like a long reader/writer) in a background thread."""
    ready = threading.Event()

    def run():
        c = sqlite3.connect(db, isolation_level=None)
        c.execute("begin exclusive")
        ready.set()
        time.sleep(seconds)
        c.execute("commit")
        c.close()

    t = threading.Thread(target=run)
    t.start()
    ready.wait()
    return t


def test_insert_retries_through_lock(monkeypatch):
    monkeypatch.setattr(database, "WRITE_TIMEOUT", 0.3)
    monkeypatch.setattr(database, "RETRY_BACKOFF", 0.5)
    db = WeatherDatabase("w.db")
    t = hold_lock("w.db", 1.0)          # longer than one attempt, shorter than all three
    db.insert_weather_data(WEATHER)
    t.join()
    assert count("w.db") == 1
    assert db.write_retries >= 1 and db.write_failures == 0


def test_insert_gives_up_after_retries(monkeypatch):
    monkeypatch.setattr(database, "WRITE_TIMEOUT", 0.1)
    monkeypatch.setattr(database, "RETRY_BACKOFF", 0.1)
    db = WeatherDatabase("w.db")
    t = hold_lock("w.db", 2.0)
    with pytest.raises(sqlite3.OperationalError):
        db.insert_magnetic_flux_data({"x": 1, "y": 2, "z": 3})
    t.join()
    assert db.write_retries == database.WRITE_RETRIES - 1
    assert db.write_failures == 1
    assert count("w.db", "magnetic_flux_data") == 0


def make_daemon(**kw):
    from station.daemon import WeatherDaemon
    return WeatherDaemon(db_path="w.db", log_file="d.log", pid_file="d.pid", silent=True, **kw)


def test_log_follows_rotation():
    d = make_daemon()
    d.logger.info("before rotation")
    os.rename("d.log", "d.log.1")       # what logrotate does
    d.logger.info("after rotation")
    assert "before rotation" in open("d.log.1").read()
    assert "after rotation" in open("d.log").read()
    assert "after rotation" not in open("d.log.1").read()


def test_sigusr1_reopen_replaces_handlers():
    d = make_daemon()
    d.reopen_log_file(None, None)
    d.logger.info("main loop tick")     # flag only; nothing reopened yet
    d._do_reopen_log()
    root = logging.getLogger()
    assert len([h for h in root.handlers if isinstance(h, logging.FileHandler)]) == 1
    assert "Log file reopened" in open("d.log").read()


def test_per_message_logs_are_debug():
    d = make_daemon()
    d.on_data_received("backacres/house/weatherstation/weathermeters/", WEATHER)
    assert "Weather data received" not in open("d.log").read()
    v = make_daemon(verbose=True)
    v.on_data_received("backacres/house/weatherstation/weathermeters/", WEATHER)
    assert "Weather data received" in open("d.log").read()


def test_default_client_is_clean_session():
    from station.mqtt_subscriber import WeatherMQTTSubscriber
    s = WeatherMQTTSubscriber(db_path="w.db")
    assert not s.persistent and s.client_id.startswith("weatherstation-")


@pytest.mark.integration
def test_persistent_session_queues_while_offline():
    """Broker queues QoS 1 messages for a persistent session while the subscriber is down."""
    import paho.mqtt.client as mqtt
    import paho.mqtt.publish as publish
    from station.mqtt_subscriber import WeatherMQTTSubscriber

    cid = f"wx-test-{uuid.uuid4().hex[:8]}"
    base = f"test/weatherstation/{cid}"
    topic = f"{base}/weathermeters/"

    def wait(pred, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if pred():
                return True
            time.sleep(0.1)
        return False

    s = WeatherMQTTSubscriber(db_path="w.db", client_id=cid, topic=f"{base}/#")
    s.start()
    assert wait(s.is_connected)
    time.sleep(0.5)                     # let SUBACK land
    s.stop()

    publish.single(topic, json.dumps(WEATHER), qos=1, hostname="localhost")   # while offline

    s2 = WeatherMQTTSubscriber(db_path="w.db", client_id=cid, topic=f"{base}/#")
    s2.start()
    try:
        assert wait(lambda: count("w.db") == 1), "queued message was not delivered"
    finally:
        s2.stop()
        # Purge the session from the broker
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid, clean_session=True)
        c.connect("localhost", 1883)
        c.disconnect()
