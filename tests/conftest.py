"""Session-wide test isolation.

Production DB guard: every module in this repo defaults to the live database at
/deepsink1/weatherstation/data/weather_data.db, which weather-daemon writes to
every ~2.5 s (rollback-journal mode). A test that opened it could hold a lock
and make the daemon drop readings (seen 2026-12-05: 26 lost inserts while the
GUI/harness read the live file). Any sqlite3.connect() naming that path fails.

Working directory: each test runs in its own tmp_path, so cwd-relative files
(test_weather.db, weather_station_calibration.json, plot output) land there.

Integration tests (live MQTT broker, network) are opt-in: --run-integration.
"""
import os
import sqlite3

import pytest

PRODUCTION_DB = os.path.realpath("/deepsink1/weatherstation/data/weather_data.db")
_real_connect = sqlite3.connect


def _guarded_connect(database, *args, **kwargs):
    target = str(database)
    if target.startswith("file:"):
        target = target[5:].split("?", 1)[0]
    if os.path.realpath(target) == PRODUCTION_DB:
        raise RuntimeError(f"tests must not open the production database ({PRODUCTION_DB})")
    return _real_connect(database, *args, **kwargs)


sqlite3.connect = _guarded_connect


def pytest_addoption(parser):
    parser.addoption("--run-integration", action="store_true",
                     help="run tests marked 'integration' (live MQTT broker / network)")


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: needs live services; opt-in via --run-integration")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-integration"):
        return
    skip = pytest.mark.skip(reason="integration test; use --run-integration")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _isolated_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
