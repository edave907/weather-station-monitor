# RCA — `weather_gui_tk.py` 100% CPU + 10 GB RSS after 16-day uptime

**Filed:** 2026-05-12
**Incident:** Prometheus alerts `HighProcessCpu` / `CriticalProcessCpu` / `UserServiceHighMemory` had been continuously firing on `woodsmoke` since 08:55 UTC. Investigation tracked them all to a single long-running `python weather_gui_tk.py` instance (PID 2531410, parent: an interactive bash shell, no systemd supervision). Process was killed during the investigation — alerts cleared. RCA below; **fix work is open**.

---

## 1. Symptoms observed

| Metric | Value at time of investigation |
|---|---|
| Process | `python weather_gui_tk.py` (PID 2531410) |
| Uptime | **16 days, 7 hours, 25 minutes** (launched 2026-04-26) |
| Live CPU (top, R-state) | **100.0%** on one core |
| ps lifetime-average CPU | 7.3% (deceptive — averaged across 16 days; bursts to 100% periodically) |
| Cumulative CPU time | 28 h 56 min |
| **RSS** | **10.5 GB** (10,466,312 KB) |
| VSZ | 11.3 GB |
| Threads | 19 |
| Open FDs | 7 |
| Network | none (reads local SQLite only) |
| Python | `/home/usr/local/bin/python3.12` (custom build) |

The Prometheus rules at `~/projects/promethius_manager/config/rules/process_alerts.yml`:

```yaml
- alert: HighProcessCpu
  expr: sum without(mode) (rate(namedprocess_namegroup_cpu_seconds_total[5m])) * 100 > 60
  for: 10m
- alert: CriticalProcessCpu
  expr: sum without(mode) (rate(namedprocess_namegroup_cpu_seconds_total[5m])) * 100 > 90
  for: 30m
```

…aggregate by `groupname`. The `groupname="python"` row was at **101.1%** in the 5-minute rate window (verified via Prometheus query `topk(5, sum without(mode) (rate(namedprocess_namegroup_cpu_seconds_total[5m])) * 100)`). 8 processes in that group; the GUI was responsible for essentially all of it.

## 2. What the script does

Single-file Tkinter GUI displaying weather-station data from a local SQLite (`weather_data.db`). Polls on a 30-second auto-refresh timer, redraws matplotlib charts in a `FigureCanvasTkAgg`. No network egress; reads only.

Relevant structural points from the code:

| Line | Construct | Notes |
|---|---|---|
| `weather_gui_tk.py:10-13` | `import matplotlib.pyplot as plt` + `from matplotlib.figure import Figure` | Uses `Figure(...)` directly, NOT `pyplot.figure()`. Good — avoids pyplot's global registry. |
| `weather_gui_tk.py:222` | `self.fig = Figure(figsize=(8, 6), dpi=80)` | Single Figure created at GUI init, reused. Good. |
| `weather_gui_tk.py:230` | `self.canvas = FigureCanvasTkAgg(self.fig, charts_frame)` | Single Canvas. Good. |
| `weather_gui_tk.py:978` | `self.fig.clear()` at refresh-start | Clears axes from the Figure. Good. |
| `weather_gui_tk.py:1107` | `ax = self.fig.add_subplot(num_charts, 1, i + 1)` | Adds fresh subplots into the same Figure each refresh. |
| `weather_gui_tk.py:1182-1202` | `auto_refresh_worker` background thread + `self.root.after(0, …)` callbacks to refresh on Tk main thread every 30 s | The refresh cadence. |
| `weather_gui_tk.py:38-44` | `self.chart_cache = { 'last_range': None, 'weather_data': None, 'magnetic_flux_data': None, … }` | Cached query results retained across refreshes; 30s cache window. |

## 3. Diagnosis

The script's matplotlib idioms are **mostly correct** for a long-running Tk app — it uses `Figure()` not `pyplot.figure()`, holds single references to `self.fig` and `self.canvas`, and calls `self.fig.clear()` before adding subplots on each refresh. So this isn't the textbook "every redraw creates a new Figure pyplot never releases" leak.

That makes the 10.5 GB RSS notable. Likely contributors (ranked by probability — each needs verification):

### 3.1 Suspect A — `self.chart_cache['weather_data']` growing unboundedly with database size

The cache dict at line 38 stores the most-recent query result. If `get_chart_time_range()` widens over time (operator chooses "All time" / a long custom range, or the default range scales with DB age), each cached `weather_data` payload grows. After 16 days of accumulated weather samples (call it 30 s/sample × 24 h × 60 m × 60 s × 16 days = **~46 k samples**, multiplied by however many fields per row, multiplied by 19 columns or so), the cache alone could hold hundreds of MB. Compounded by SQLite cursor + result-row tuples held alive while charts redraw.

**Verify:** add a `print(len(weather_data))` near `self.chart_cache['weather_data'] = weather_data` and run for an hour with the typical refresh range. If the count grows over time (vs. staying constant per the `max_points = 2000` cap visible at line 1004), this is the leak.

### 3.2 Suspect B — matplotlib subplot artists not fully released by `fig.clear()`

`Figure.clear()` releases axes from the figure but matplotlib retains internal caches: font glyphs, transform stacks, tight_layout's sub-objects, colorbars, legends. After 16 days × 30 s = **~46,000 redraws**, even small per-redraw residuals accumulate. The `tight_layout()` call on line 1166 in particular is known for leaving small references behind in older matplotlib versions.

**Verify:** `tracemalloc` snapshot before and after 10-100 manual refreshes; diff to see which Python objects grew the most. `tracemalloc.start()` at GUI init, periodic `take_snapshot().statistics('lineno')` to file.

### 3.3 Suspect C — Tkinter image references in `FigureCanvasTkAgg.draw()`

`FigureCanvasTkAgg.draw()` renders the figure to a `PhotoImage` and updates the canvas widget. If old `PhotoImage` references are kept by the canvas (Tk's reference handling is famously footgunny), they accumulate. 46k draws of 8×6×80 dpi RGBA = 1.5 MB each = ~70 GB if every one were retained, so we'd expect this to manifest much earlier than 10 GB if it were the dominant issue — but partial retention (1-in-N) could plausibly account for some.

### 3.4 Suspect D — SQLite connection / cursor lifecycle in `database.py`

If `WeatherDatabase.query_*()` doesn't `.close()` its cursors, SQLite's result-row buffers and statement cache grow inside the connection's memory pool. The script holds `self.database` for the GUI's lifetime, so any per-query allocation that isn't released by GC stays in-process forever.

**Verify:** inspect `database.py` for `with conn:` / `try…finally cur.close()` patterns. If queries return `cur.fetchall()` and never explicitly close, that's the smoking gun.

### 3.5 Why 100% CPU follows from the memory leak

Once the heap is large, Python's reference-counting GC sweeps walk an enormous object graph on every collection cycle. The GC threshold is fixed (`gen0 = 700` allocations by default), and a refreshing GUI allocates plenty per second. Each gen2 collection — triggered every few minutes once gen1 grows — has to walk all 10 GB of objects. That's where the 100% bursts come from. **Fix the memory leak and the CPU will follow.**

## 4. Recommended remediation, in order

### 4.1 Operational guard (10 minutes, lowest-risk first)

Bound runaway growth even if the underlying leak isn't fixed yet. Convert from "launch from a shell, runs forever" to a systemd **user** timer that restarts the GUI nightly:

```ini
# ~/.config/systemd/user/weather_gui.service
[Unit]
Description=Weather Station GUI (Tkinter)
After=graphical-session.target

[Service]
Type=simple
WorkingDirectory=%h/projects/weatherstation
ExecStart=/home/usr/local/bin/python3.12 %h/projects/weatherstation/weather_gui_tk.py
Restart=on-failure
RestartSec=10s
Environment=DISPLAY=:0

[Install]
WantedBy=default.target
```

```ini
# ~/.config/systemd/user/weather_gui-restart.timer
[Unit]
Description=Nightly restart of weather GUI to bound resource accumulation

[Timer]
OnCalendar=*-*-* 04:00:00
Persistent=true
Unit=weather_gui-restart.service

[Install]
WantedBy=timers.target
```

```ini
# ~/.config/systemd/user/weather_gui-restart.service
[Unit]
Description=Restart weather_gui.service

[Service]
Type=oneshot
ExecStart=/usr/bin/systemctl --user restart weather_gui.service
```

`systemctl --user daemon-reload && systemctl --user enable --now weather_gui.service weather_gui-restart.timer`. With a 24-hour bound, even a fast leak can't reach 10 GB.

### 4.2 Find + fix the leak (1-2 hours)

In order of cheapness-to-confirm:

1. **`database.py` audit.** Open the file, find every method that returns query results. Ensure cursors close (`with conn:` or `try…finally cur.close()`); avoid storing the connection's `cursor` as an instance attribute.
2. **Cap `self.chart_cache` size.** If `weather_data` is a list/array of tuples, length-cap to e.g. `max_points = 2000` per the comment at line 1004 (that cap may not be enforced on the cached side, only the rendering side — verify).
3. **Add `gc.collect()` after each refresh.** Diagnostic, not a fix. If a forced full collection after `refresh_charts` returns the RSS to a stable baseline, the leak is reference-cycle / generational. If it doesn't, the leak is in C-extension space (matplotlib/Tk allocations not under Python GC).
4. **`tracemalloc` profiling.** Run for 30 minutes with snapshots every 5 minutes. The diff between snapshots tells you exactly which `(filename, line)` is accumulating bytes. This is the definitive diagnostic.
5. **If matplotlib internal:** explicitly call `gc.collect()` then `self.fig.clf()` then `matplotlib.pyplot.close('all')` despite not using pyplot directly — closes any pyplot-tracked figures that might have been created by imported helper modules.

### 4.3 Charting architecture change (4-8 hours, biggest lift)

Move chart rendering off the GUI main loop entirely. Two flavors:

- **Headless rendering to file:** the auto-refresh worker writes the latest chart to `weather_data/charts/latest.png` (matplotlib's `Agg` backend, no Tk involved). The GUI displays the PNG via `tk.PhotoImage` with explicit `del` of the previous image. Decouples GUI lifetime from matplotlib state. Bonus: the PNG is also serveable by any future web frontend.
- **Subprocess worker:** the chart-rendering worker is a subprocess that exits after each render. Whatever it leaks dies with it. The GUI just `subprocess.run(['python', 'render_chart.py', '--out', 'tmp.png'])` and shows the result.

Architecturally cleaner but requires real refactoring; defer until 4.1 + 4.2 prove insufficient.

## 5. Verification after fix

Reproducible test: start the GUI, capture `ps -p <pid> -o rss` once per minute for 4 hours, plot.

- **Good:** RSS stabilizes (plateau within first hour, then stays constant ±5%).
- **Acceptable:** RSS grows ~slowly (a few MB / hour). Operational guard in 4.1 catches it.
- **Bad:** RSS keeps growing linearly with time, like before.

Companion check: Prometheus `HighProcessCpu` shouldn't re-fire for `groupname="python"` once the leak is bounded.

## 6. Outside scope for this RCA

- The Prometheus alert pipeline is operator-facing infrastructure; tuning the rule thresholds (e.g. excluding `groupname="python"` for known-acceptable GUI processes) is one option, but not the right one — better to fix the leak so alerts mean what they say.
- `groupname="python"` aggregates all processes whose `comm` is exactly `python`. After fixing the weather GUI, other Python processes (`stt_server.py`, `tts_server.py`, the polis run scripts, `weather_gui_tk.py` itself when fixed) will continue to contribute small amounts. If the aggregate-group alerting is still noisy after the fix, that's a Prometheus tuning concern, not a weatherstation concern.

## 7. References

- Code: `/home/david/projects/weatherstation/weather_gui_tk.py`, in particular lines 38-44 (cache init), 222-232 (Figure/Canvas setup), 974-1167 (refresh path), 1179-1207 (auto-refresh thread).
- Prometheus rule definitions: `~/projects/promethius_manager/config/rules/process_alerts.yml`.
- Live alert state during incident (visible at `http://127.0.0.1:9093/api/v2/alerts`): `HighProcessCpu` firing since 2026-05-12 08:55 UTC, `CriticalProcessCpu` firing since 09:16 UTC, `UserServiceHighMemory` firing since 20:58 UTC.
- Investigation transcript: Diaspora project `ENGINEERING_LOG.md` 2026-05-12 (alerts-pipeline entry, "Followups" section).
