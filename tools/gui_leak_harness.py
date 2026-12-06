#!/usr/bin/env python3
"""Accelerated leak harness for gui/app.py (Tkinter GUI).

Usage: TM_FRAMES=0 xvfb-run -a .venv/bin/python tools/gui_leak_harness.py --mode threaded --iters 500
(TM_FRAMES=N enables tracemalloc with N frames; FH=secs dumps stacks periodically.)

Drives N refresh cycles at a fast cadence instead of every 30 s, sampling
RSS, thread count and tracemalloc. Modes:
  threaded - production path: root.after -> refresh_data -> bg thread -> refresh_charts
  sync     - refresh_charts called directly on the Tk main thread
"""
import argparse, gc, os, sys, threading, tracemalloc, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from gui import app as wg

p = argparse.ArgumentParser()
p.add_argument("--mode", choices=["threaded", "sync"], default="threaded")
p.add_argument("--iters", type=int, default=600)
p.add_argument("--interval-ms", type=int, default=150)
p.add_argument("--range", default="1 Hour")
p.add_argument("--every", type=int, default=50)
p.add_argument("--db", default="/deepsink1/weatherstation/data/weather_data.db",
               help="DB to read; prefer a snapshot (reads of the live DB can make weather-daemon drop inserts)")
a = p.parse_args()

def rss_mb():
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmRSS"):
                return int(line.split()[1]) / 1024

import faulthandler; faulthandler.dump_traceback_later(int(os.environ.get("FH", "0")) or 10**6, repeat=True)
TM = int(os.environ.get("TM_FRAMES", "10"))
if TM: tracemalloc.start(TM)
app = wg.WeatherGUI(a.db)
app.running = False            # stop the 30 s worker; we drive refreshes ourselves
app.time_range_var.set(a.range)
app.selected_charts = ["Temperature", "Humidity", "Pressure"]

state = {"i": 0, "snap0": None, "rss0": None}

def step():
    i = state["i"]
    if i == 20:  # warm-up done: take baseline
        gc.collect()
        state["snap0"] = tracemalloc.take_snapshot() if TM else None
        state["rss0"] = rss_mb()
    if i % a.every == 0:
        cur, peak = tracemalloc.get_traced_memory()
        print(f"iter {i:5d} rss {rss_mb():8.1f} MB  py-traced {cur/1e6:7.1f} MB  "
              f"threads {threading.active_count():3d}  axes {len(app.fig.axes)}", flush=True)
    if i >= a.iters:
        gc.collect()
        print(f"\nRSS growth since warm-up: {rss_mb()-state['rss0']:+.1f} MB over {a.iters-20} refreshes")
        if not TM:
            app.root.destroy(); return
        snap = tracemalloc.take_snapshot()
        print("Top tracemalloc growth (by line):")
        for st in snap.compare_to(state["snap0"], "lineno")[:12]:
            print("  ", st)
        print("Top growth (traceback of #1):")
        top = snap.compare_to(state["snap0"], "traceback")[0]
        for line in top.traceback.format()[-12:]:
            print("    ", line)
        app.root.destroy()
        return
    if a.mode == "threaded":
        app.refresh_data()
    else:
        app.refresh_charts()
    state["i"] += 1
    app.root.after(a.interval_ms, step)

app.root.after(2000, step)
app.root.mainloop()
