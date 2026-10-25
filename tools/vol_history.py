"""Realised volatility history for the volatility guard (docs/volatility.md), from cached Binance 1-minute candles
(tools/fetch_klines.py). Pure Python, no account.

    .venv\\Scripts\\python.exe tools\\vol_history.py            # prints markdown tables, writes data/vol_profile.json

Measures (per coin, per 1-minute candle): r = close-to-close log return in bps, range = (high - low) / close in bps.
"Vol ratio" of a window = sqrt(mean r^2 inside / mean r^2 overall): 1.0 = an average minute, 2.0 = twice as
volatile. Event study: each event window against the same clock window on the previous 20 weekdays without events.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lbot.volguard import ET, load_calendar  # noqa: E402

CACHE = ROOT / "data" / "cache" / "klines"
SYMS = ["BTC", "ETH", "SOL"]
UTC = timezone.utc


def load(sym: str):
    """[(t_s, r_bps, range_bps)] for consecutive minutes."""
    rows = []
    with (CACHE / f"{sym}USDT-1m.csv").open(newline="") as f:
        for r in csv.reader(f):
            rows.append((int(r[0]) // 1000, float(r[2]), float(r[3]), float(r[4])))
    out = []
    for (t0, _, _, c0), (t1, h, lo, c1) in zip(rows, rows[1:]):
        if t1 - t0 != 60 or c0 <= 0 or c1 <= 0:
            continue
        out.append((t1, math.log(c1 / c0) * 1e4, (h - lo) / c1 * 1e4))
    return out


_off_cache: dict = {}


def et_parts(t: int):
    """(weekday, minute of day) in New York time."""
    day = t // 86400
    off = _off_cache.get(day)
    if off is None:
        off = _off_cache[day] = int(datetime.fromtimestamp(day * 86400 + 43200, ET).utcoffset().total_seconds())
    lt = t + off
    return (lt // 86400 + 3) % 7, (lt % 86400) // 60          # 1970-01-01 was a Thursday (3)


def utc_parts(t: int):
    return (t // 86400 + 3) % 7, (t % 86400) // 60


WINDOWS = [   # (name, clock, days, start_min, end_min)
    ("US open 09:30-10:00 ET", "et", range(5), 570, 600),
    ("US open hour 09:30-10:30 ET", "et", range(5), 570, 630),
    ("US data 08:30-09:00 ET", "et", range(5), 510, 540),
    ("US close 15:45-16:15 ET", "et", range(5), 945, 975),
    ("00:00 UTC +-15 min", "utc", range(7), 1425, 15),
    ("Funding 00/08/16 UTC +-5 min", "utc8", range(7), 0, 0),
    ("Every hour :58-:02 UTC", "hourly", range(7), 0, 0),
    ("Weekend (Sat-Sun UTC)", "utc", (5, 6), 0, 1440),
    ("Weekdays (Mon-Fri UTC)", "utc", range(5), 0, 1440),
]


def in_window(t: int, w) -> bool:
    _, clock, days, a, b = w
    if clock == "et":
        wd, m = et_parts(t)
    else:
        wd, m = utc_parts(t)
    if clock == "utc8":
        return m % 480 >= 475 or m % 480 < 5
    if clock == "hourly":
        return m % 60 >= 58 or m % 60 < 2
    if wd not in days and not (a > b and m < b and (wd - 1) % 7 in days):
        return False
    return (a <= m < b) if a <= b else (m >= a or m < b)


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * (len(xs) - 1)))]


def main() -> int:
    events = load_calendar(ROOT / "data" / "events.yaml")
    prof = {"source": "Binance USDT-perp 1m candles", "coins": {}}
    hour_tab = {}
    for sym in SYMS:
        d = load(sym)
        t0, t1 = d[0][0], d[-1][0]
        var_all = statistics.fmean(r * r for _, r, _ in d)
        rng_all = statistics.fmean(g for _, _, g in d)
        # hour of day (UTC) x weekday/weekend
        acc = defaultdict(list)
        for t, r, g in d:
            wd, m = utc_parts(t)
            acc[(m // 60, wd >= 5)].append(r * r)
        hour_tab[sym] = {k: math.sqrt(statistics.fmean(v) / var_all) for k, v in acc.items()}
        # named windows
        wins = {}
        for w in WINDOWS:
            v = [r * r for t, r, _ in d if in_window(t, w)]
            g = [x for t, _, x in d if in_window(t, w)]
            wins[w[0]] = {"vol_ratio": round(math.sqrt(statistics.fmean(v) / var_all), 2),
                          "range_ratio": round(statistics.fmean(g) / rng_all, 2), "minutes": len(v)}
        # event study
        by_t = {t: (r, g) for t, r, g in d}
        ev_rows = defaultdict(list)
        ev_ts = [(e.start, e.end) for e in events]
        for e in events:
            if not (t0 <= e.start and e.end <= t1):
                continue
            span = range(int(e.start) // 60 * 60 + 60, int(e.end) // 60 * 60 + 60, 60)
            vin = [by_t[t][0] ** 2 for t in span if t in by_t]
            base = []
            k, day = 0, 1
            while k < 20 and day < 60:
                sh = day * 86400
                day += 1
                if (datetime.fromtimestamp(e.start - sh, ET).weekday() >= 5 or
                        any(a <= e.start - sh < b or a < e.end - sh <= b for a, b in ev_ts)):
                    continue
                base += [by_t[t - sh][0] ** 2 for t in span if t - sh in by_t]
                k += 1
            if vin and base:
                mx = max(abs(by_t[t][0]) for t in span if t in by_t)
                ev_rows[e.kind].append((math.sqrt(statistics.fmean(vin) / statistics.fmean(base)), mx))
        evs = {k: {"n": len(v), "vol_ratio_median": round(statistics.median(x for x, _ in v), 2),
                   "vol_ratio_max": round(max(x for x, _ in v), 2),
                   "max_1m_move_bps_median": round(statistics.median(m for _, m in v), 1)} for k, v in ev_rows.items()}
        # live filter calibration
        rngs = [g for _, _, g in d]
        absr = [abs(r) for _, r, _ in d]
        prof["coins"][sym] = {
            "from": datetime.fromtimestamp(t0, UTC).strftime("%Y-%m-%d"), "to": datetime.fromtimestamp(t1, UTC).strftime("%Y-%m-%d"),
            "minutes": len(d), "vol_1m_bps": round(math.sqrt(var_all), 2), "range_1m_bps_mean": round(rng_all, 2),
            "range_1m_bps_pct": {q: round(pct(rngs, q), 1) for q in (0.5, 0.9, 0.99, 0.999)},
            "move_1m_bps_pct": {q: round(pct(absr, q), 1) for q in (0.5, 0.9, 0.99, 0.999)},
            "windows": wins, "events": evs}
    out = ROOT / "data" / "vol_profile.json"
    out.write_text(json.dumps({**prof, "hour_of_day_vol_ratio_utc": {
        s: {f"{h:02d}{'we' if we else 'wd'}": round(v, 2) for (h, we), v in sorted(t.items())} for s, t in hour_tab.items()}},
        indent=1), encoding="utf-8")

    # ------------------------------------------------------------------ markdown
    c = prof["coins"]
    print(f"Data: {c['BTC']['from']} to {c['BTC']['to']} ({c['BTC']['minutes']:,} minutes per coin)\n")
    print("| coin | 1-min vol bps | 1-min range bps: p50 / p90 / p99 / p99.9 | 1-min move bps: p50 / p90 / p99 / p99.9 |")
    print("|---|---|---|---|")
    for s in SYMS:
        x = c[s]
        rp, mp = x["range_1m_bps_pct"], x["move_1m_bps_pct"]
        print(f"| {s} | {x['vol_1m_bps']} | {rp[0.5]} / {rp[0.9]} / {rp[0.99]} / {rp[0.999]} | "
              f"{mp[0.5]} / {mp[0.9]} / {mp[0.99]} / {mp[0.999]} |")
    print("\nNamed windows, vol ratio (1.0 = an average minute), BTC / ETH / SOL:\n")
    print("| window | BTC | ETH | SOL |")
    print("|---|---|---|---|")
    for w in WINDOWS:
        print(f"| {w[0]} | " + " | ".join(str(c[s]['windows'][w[0]]['vol_ratio']) for s in SYMS) + " |")
    print("\nScheduled events (window vs the same clock window on the 20 previous event-free weekdays):\n")
    print("| event | n | vol ratio median BTC / ETH / SOL | vol ratio max BTC / ETH / SOL | median largest 1-min move bps BTC / ETH / SOL |")
    print("|---|---|---|---|---|")
    for k in ("FOMC", "CPI", "NFP"):
        if all(k in c[s]["events"] for s in SYMS):
            e = [c[s]["events"][k] for s in SYMS]
            print(f"| {k} | {e[0]['n']} | " + " / ".join(str(x["vol_ratio_median"]) for x in e) + " | "
                  + " / ".join(str(x["vol_ratio_max"]) for x in e) + " | "
                  + " / ".join(str(x["max_1m_move_bps_median"]) for x in e) + " |")
    print("\nHour of day (UTC) vol ratio, weekdays / weekend, BTC:\n")
    print("| UTC hour | " + " | ".join(f"{h:02d}" for h in range(24)) + " |")
    print("|---|" + "---|" * 24)
    for we, lab in ((False, "Mon-Fri"), (True, "Sat-Sun")):
        print(f"| {lab} | " + " | ".join(f"{hour_tab['BTC'].get((h, we), 0):.2f}" for h in range(24)) + " |")
    worst = sorted(((v, h, we) for (h, we), v in hour_tab["BTC"].items()), reverse=True)[:6]
    print("\nWorst BTC hours: " + ", ".join(f"{h:02d}:00 UTC {'Sat-Sun' if we else 'Mon-Fri'} ({v:.2f})" for v, h, we in worst))
    return 0


if __name__ == "__main__":
    sys.exit(main())
