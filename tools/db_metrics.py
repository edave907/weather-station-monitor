#!/usr/bin/env python3
"""Storage, coverage and data-quality metrics for the weather station DB.

Never runs on the live database directly: long reads of the live file (rollback
journal, SMR disk) make weather-daemon drop inserts. Point it at a snapshot, or
pass --snapshot to take one with the SQLite backup API from a warm page cache
(~2 s read lock, inside the daemon's 5 s busy timeout).

    .venv/bin/python tools/db_metrics.py --snapshot /path/snap.db
    .venv/bin/python tools/db_metrics.py /path/snap.db

Time-ordered metrics use id / created_at (server receive time). The device
`timestamp` column is unreliable: 1970-epoch rows when the ESP32 boots without
NTP (see ENGINEERING_LOG.md 2026-12-05, DB audit).
"""
import argparse
import os
import sqlite3
import statistics as st
import sys
import time
from datetime import datetime, timezone

LIVE_DB = "/deepsink1/weatherstation/data/weather_data.db"


def take_snapshot(dest: str) -> None:
    with open(LIVE_DB, "rb") as f:          # warm the page cache so the locked copy is fast
        while f.read(1 << 24):
            pass
    src = sqlite3.connect(f"file:{LIVE_DB}?mode=ro", uri=True, timeout=10)
    dst = sqlite3.connect(dest)
    t = time.time()
    src.backup(dst, pages=-1)
    print(f"snapshot {dest} in {time.time() - t:.2f} s; integrity {dst.execute('pragma integrity_check').fetchone()[0]}")
    dst.close(); src.close()


def utc(t: int) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M")


def pct(vals, p):
    return vals[int(p * (len(vals) - 1))]


def report(db: str) -> None:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    q = lambda s, *a: c.execute(s, a).fetchall()
    one = lambda s, *a: c.execute(s, a).fetchone()

    print("\n### Storage")
    ps, pc = one("pragma page_size")[0], one("pragma page_count")[0]
    print(f"file {ps * pc / 2**20:.1f} MiB, freelist {one('pragma freelist_count')[0]} pages")
    try:
        for n, b in q("select name, sum(pgsize) from dbstat group by name order by 2 desc limit 8"):
            print(f"  {n:28s} {b / 2**20:8.1f} MiB {100 * b / (ps * pc):5.1f}%")
    except sqlite3.OperationalError:
        print("  (dbstat not compiled into this sqlite3)")
    for t in ("weather_data", "magnetic_flux_data", "usgs_magnetic_data"):
        print(f"  rows {t}: {one(f'select count(*) from {t}')[0]:,}")

    print("\n### Coverage (created_at, server time)")
    for t in ("weather_data", "magnetic_flux_data"):
        ts = [r[0] for r in q(f"select cast(strftime('%s', created_at) as integer) from {t} order by id")]
        d = [b - a for a, b in zip(ts, ts[1:])]
        gaps = sorted(((g, a) for a, g in zip(ts, d) if g > 60), reverse=True)
        span = ts[-1] - ts[0]
        down = sum(g for g, _ in gaps)
        print(f"  {t}: {utc(ts[0])} → {utc(ts[-1])} UTC, cadence {st.median(d)} s, "
              f"{len(gaps)} gaps >60 s = {down / 3600:.1f} h, uptime {100 * (1 - down / span):.2f}%")
        for g, a in gaps[:5]:
            print(f"      {utc(a)} UTC +{g / 3600:.1f} h")

    print("\n### Device clock (1970-epoch rows)")
    n, lo, hi = one("select count(*), min(created_at), max(created_at) from weather_data where timestamp < 100000000")
    print(f"  {n:,} rows ({100 * n / one('select count(*) from weather_data')[0]:.1f}%), received {lo} → {hi}")

    print("\n### Value quality (weather_data)")
    for col, (a, b) in {"temperature": (-60, 45), "humidity": (0, 100), "pressure": (850, 1090)}.items():
        vals = sorted(r[0] for r in q(f"select {col} from weather_data where {col} is not null and id % 20 = 0"))
        oor = one(f"select count(*) from weather_data where {col} < ? or {col} > ?", a, b)[0]
        print(f"  {col:12s} p1 {pct(vals, .01):8.2f} median {pct(vals, .5):8.2f} p99 {pct(vals, .99):8.2f} "
              f"max {vals[-1]:8.2f}  outside {a}..{b}: {oor:,}")
    print(f"  irradiance at full scale (27306.25): {one('select count(*) from weather_data where irradiance = 27306.25')[0]:,}")
    for col, lim in (("temperature", 3), ("pressure", 3), ("humidity", 15)):
        n = one(f"""select count(*) from (select {col} - lag({col}) over (order by id) dv,
                   strftime('%s', created_at) - lag(strftime('%s', created_at)) over (order by id) dt
                   from weather_data) where dt <= 10 and abs(dv) > ?""", lim)[0]
        print(f"  spikes {col} |Δ|>{lim} within 10 s: {n:,}")
    for col in ("anemometer_count", "rain_gauge_count"):
        n = one(f"select count(*) from (select {col} - lag({col}) over (order by id) dv from weather_data) where dv < 0")[0]
        print(f"  counter resets {col}: {n}")

    print("\n### Magnetometer")
    mags = sorted(r[0] for r in q("select sqrt(x*x + y*y + z*z) * 9.174e-2 from magnetic_flux_data where id % 20 = 0"))
    print(f"  |B| µT (9.174e-8 T/LSb): p1 {pct(mags, .01):.1f} median {pct(mags, .5):.1f} p99 {pct(mags, .99):.1f}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("db", help="snapshot DB to analyse (or destination path with --snapshot)")
    ap.add_argument("--snapshot", action="store_true", help=f"first snapshot {LIVE_DB} to DB")
    a = ap.parse_args()
    if os.path.realpath(a.db) == os.path.realpath(LIVE_DB):
        sys.exit("refusing to analyse the live DB; use --snapshot /path/copy.db")
    if a.snapshot:
        take_snapshot(a.db)
    report(a.db)


if __name__ == "__main__":
    main()
