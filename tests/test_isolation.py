"""The conftest guard must stop tests from touching the production database."""
import sqlite3

import pytest

from station.database import WeatherDatabase
from tests.conftest import PRODUCTION_DB


@pytest.mark.parametrize("path", [PRODUCTION_DB, f"file:{PRODUCTION_DB}?mode=ro"])
def test_sqlite_connect_to_production_refused(path):
    with pytest.raises(RuntimeError, match="production database"):
        sqlite3.connect(path, uri=path.startswith("file:"))


def test_weather_database_default_path_refused():
    # WeatherDatabase() defaults to the production path; it must not open it under test.
    with pytest.raises(RuntimeError, match="production database"):
        WeatherDatabase()
