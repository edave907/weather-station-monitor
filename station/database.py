"""
Database interface for weather station data storage and retrieval.
"""
import logging
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Writes wait up to WRITE_TIMEOUT s for a lock, then retry. Worst case per insert is
# about WRITE_RETRIES * WRITE_TIMEOUT + backoff (~33 s), which stays inside the MQTT
# keepalive window (broker drops the client after 1.5 * 60 s without a ping).
WRITE_TIMEOUT = 10.0
WRITE_RETRIES = 3
RETRY_BACKOFF = 1.0


class WeatherDatabase:
    """Handles weather station data storage and retrieval."""

    def __init__(self, db_path: str = "/deepsink1/weatherstation/data/weather_data.db"):
        self.db_path = db_path
        self.write_retries = 0      # lock waits that needed another attempt
        self.write_failures = 0     # inserts dropped after all retries
        self.init_database()

    def init_database(self) -> None:
        """Initialize database tables if they don't exist."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()

            # Weather data table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS weather_data (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp INTEGER NOT NULL,
                    sample_interval INTEGER,
                    temperature REAL,
                    humidity REAL,
                    pressure REAL,
                    irradiance REAL,
                    wind_direction INTEGER,
                    rain_gauge_count INTEGER,
                    anemometer_count INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Magnetic flux sensor data table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS magnetic_flux_data (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    x REAL NOT NULL,
                    y REAL NOT NULL,
                    z REAL NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Create indexes for better query performance
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_weather_timestamp ON weather_data(timestamp)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_weather_created ON weather_data(created_at)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_flux_created ON magnetic_flux_data(created_at)")

            conn.commit()

    def _write(self, sql: str, params: Tuple) -> None:
        """Execute one INSERT, retrying when the database is locked by a reader."""
        for attempt in range(1, WRITE_RETRIES + 1):
            try:
                with closing(sqlite3.connect(self.db_path, timeout=WRITE_TIMEOUT)) as conn:
                    with conn:                      # commit, or roll back on error
                        conn.execute(sql, params)
                return
            except sqlite3.OperationalError as e:
                if "locked" not in str(e) and "busy" not in str(e):
                    raise
                if attempt == WRITE_RETRIES:
                    self.write_failures += 1
                    raise
                self.write_retries += 1
                logger.warning(f"database locked (attempt {attempt}/{WRITE_RETRIES}), retrying")
                time.sleep(RETRY_BACKOFF * attempt)

    def insert_weather_data(self, data: Dict) -> None:
        """Insert weather data into the database."""
        self._write("""
            INSERT INTO weather_data
            (timestamp, sample_interval, temperature, humidity, pressure,
             irradiance, wind_direction, rain_gauge_count, anemometer_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data.get('utc'),
            data.get('sampleinterval'),
            data.get('temperature'),
            data.get('humidity'),
            data.get('pressure'),
            data.get('irradiance'),
            data.get('winddirectionsensor'),
            data.get('raingaugecount'),
            data.get('anemometercount')
        ))

    def insert_magnetic_flux_data(self, data: Dict) -> None:
        """Insert magnetic flux data into the database."""
        self._write("INSERT INTO magnetic_flux_data (x, y, z) VALUES (?, ?, ?)",
                    (data.get('x'), data.get('y'), data.get('z')))

    def get_latest_weather_data(self, limit: int = 100) -> List[Tuple]:
        """Get the latest weather data entries."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT timestamp, temperature, humidity, pressure, irradiance,
                       wind_direction, rain_gauge_count, anemometer_count, created_at
                FROM weather_data
                ORDER BY created_at DESC
                LIMIT ?
            """, (limit,))
            return cursor.fetchall()

    def get_weather_data_range(self, start_time: datetime, end_time: datetime, limit: int = None, sample_interval: int = None) -> List[Tuple]:
        """Get weather data within a specific time range with optional limits and sampling."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()

            # Build query with optional sampling
            if sample_interval and sample_interval > 1:
                # Use row sampling to reduce data points for large ranges
                query = """
                    SELECT timestamp, temperature, humidity, pressure, irradiance,
                           wind_direction, rain_gauge_count, anemometer_count, created_at
                    FROM (
                        SELECT *, ROW_NUMBER() OVER (ORDER BY created_at) as rn
                        FROM weather_data
                        WHERE created_at BETWEEN ? AND ?
                    )
                    WHERE rn % ? = 1
                    ORDER BY created_at ASC
                """
                params = (start_time, end_time, sample_interval)
            else:
                query = """
                    SELECT timestamp, temperature, humidity, pressure, irradiance,
                           wind_direction, rain_gauge_count, anemometer_count, created_at
                    FROM weather_data
                    WHERE created_at BETWEEN ? AND ?
                    ORDER BY created_at ASC
                """
                params = (start_time, end_time)

            # Add limit if specified
            if limit:
                query += " LIMIT ?"
                params = params + (limit,)

            cursor.execute(query, params)
            return cursor.fetchall()

    def get_latest_magnetic_flux_data(self, limit: int = 100) -> List[Tuple]:
        """Get the latest magnetic flux data entries."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT x, y, z, created_at
                FROM magnetic_flux_data
                ORDER BY created_at DESC
                LIMIT ?
            """, (limit,))
            return cursor.fetchall()

    def get_magnetic_flux_data_range(self, start_time: datetime, end_time: datetime, limit: int = None, sample_interval: int = None) -> List[Tuple]:
        """Get magnetic flux data within a specific time range with optional limits and sampling."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()

            # Build query with optional sampling
            if sample_interval and sample_interval > 1:
                # Use row sampling to reduce data points for large ranges
                query = """
                    SELECT x, y, z, created_at
                    FROM (
                        SELECT *, ROW_NUMBER() OVER (ORDER BY created_at) as rn
                        FROM magnetic_flux_data
                        WHERE created_at BETWEEN ? AND ?
                    )
                    WHERE rn % ? = 1
                    ORDER BY created_at ASC
                """
                params = (start_time, end_time, sample_interval)
            else:
                query = """
                    SELECT x, y, z, created_at
                    FROM magnetic_flux_data
                    WHERE created_at BETWEEN ? AND ?
                    ORDER BY created_at ASC
                """
                params = (start_time, end_time)

            # Add limit if specified
            if limit:
                query += " LIMIT ?"
                params = params + (limit,)

            cursor.execute(query, params)
            return cursor.fetchall()

    def get_current_weather_summary(self) -> Optional[Dict]:
        """Get the most recent weather reading as a summary."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT temperature, humidity, pressure, irradiance,
                       wind_direction, rain_gauge_count, anemometer_count, created_at
                FROM weather_data
                ORDER BY created_at DESC
                LIMIT 1
            """)
            row = cursor.fetchone()
            if row:
                return {
                    'temperature': row[0],
                    'humidity': row[1],
                    'pressure': row[2],
                    'irradiance': row[3],
                    'wind_direction': row[4],
                    'rain_gauge_count': row[5],
                    'anemometer_count': row[6],
                    'last_updated': row[7]
                }
            return None