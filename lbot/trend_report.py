"""Weekly report of the trend paper run (lbot/trend_paper.py): equity, trades, drawdown against the backtest's
expected band, and the real paper fills against the research's slippage estimate.

Written by the runner every Monday 00:30 UTC, or by hand:
    .venv\\Scripts\\python.exe tools\\trend_report.py [--folder logs/trend-paper]
Output: <folder>/report-<YYYY-MM-DD>.md and <folder>/report-latest.md.
The expected band is backtest-data/trend/expected-bands.json (tools/trend_backtest.py): for a run of h weeks, the 5th to
95th percentile of the h-week return of the same books on Binance data since 2022, and the median and 5th-percentile
(worst) drawdown inside such a window.
"""
from __future__ import annotations

import json
import math
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from . import trend as T

ROOT = Path(__file__).resolve().parent.parent
BANDS = ROOT / "backtest-data" / "trend" / "expected-bands.json"
ON_TIME_S = 600  # a fill this long after its bar's open is late (first fill of a run, memory pause, outage)


def _rows(folder: Path):
    for p in sorted(folder.glob("trend-*.jsonl")):
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue


def _f(x, n=2):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    return f"{0.0 if round(x, n) == 0 else x:,.{n}f}"  # no "-0.00"


def daily_close_mdd(eq_rows: list[dict], menu: str, capital0: float) -> float:
    """Max drawdown (%) of the book's equity at each UTC day's last snapshot, from the start capital: the same
    sampling as the backtest band (daily closes), so the two compare like for like."""
    days: dict[str, float] = {}
    for r in eq_rows:
        v = (r.get("books") or {}).get(menu)
        if v:
            days[datetime.fromtimestamp(r["t"], timezone.utc).strftime("%Y-%m-%d")] = v["equity"]
    return 100 * T.max_drawdown([capital0] + list(days.values()))


def band_for(bands: dict, menu: str, weeks: float) -> tuple[int, dict | None]:
    h = min(max(int(round(weeks)), 1), 12)
    src = bands.get(f"binance_{menu}", {}).get("bands", {})
    return h, src.get(str(h))


def _q(d: dict, q: int):
    return d.get(str(q), d.get(q))  # JSON keys are strings


def verdict(ret_pct: float, mdd_pct: float, band: dict | None) -> str:
    if not band:
        return "no band"
    r = band["ret_pct"]
    if ret_pct < _q(r, 5):
        s = "return below the 5th pct"
    elif ret_pct > _q(r, 95):
        s = "return above the 95th pct"
    else:
        s = "return inside 5-95th"
    worse = mdd_pct < _q(band["mdd_pct"], 5)
    return s + "; " + ("drawdown deeper than 95% of backtest windows" if worse else "drawdown inside")


def build(folder: Path, bands: dict, now: float | None = None) -> str:
    now = now or time.time()
    st = json.loads((folder / "state.json").read_text())
    rows = list(_rows(folder))
    started = st["started"]
    weeks = (now - started) / (7 * 86400)
    eq_rows = [r for r in rows if r.get("kind") == "equity"]
    fills = [r for r in rows if r.get("kind") == "fill"]
    errors = [r for r in rows if r.get("kind") == "error"]
    stale = [r for r in rows if r.get("kind") in ("stale_bar", "missed_bars")]
    last_eq = {}
    for r in eq_rows:
        for m, v in (r.get("books") or {}).items():
            last_eq[m] = v
    L = []
    L.append(f"# Trend paper run: weekly report ({datetime.fromtimestamp(now, timezone.utc):%Y-%m-%d %H:%M} UTC)\n")
    L.append(f"Paper only, Lighter mainnet public data (candles, order books, hourly funding); no account, no orders. "
             f"Started {datetime.fromtimestamp(started, timezone.utc):%Y-%m-%d %H:%M} UTC, {weeks:.1f} weeks ago. "
             f"Memory pauses {st.get('mem_pause_s', 0) / 60:.0f} min; step errors {len(errors)}; stale or missed bars {len(stale)}.\n")
    L.append("## Books\n")
    L.append("| book | start $ | equity $ | return % | max DD %, daily closes (hourly marks) | DD now % | funding $ | "
             "slippage vs mid $ | fills | traded $ | fills under the venue minimum | expected h-week return % (p5 / p50 / p95) | "
             "expected DD % (p50 / p5) | verdict |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for m, b in st["books"].items():
        e = last_eq.get(m, {})
        eq = e.get("equity", b["capital0"])
        ret = 100 * (eq / b["capital0"] - 1.0)
        mdd = daily_close_mdd(eq_rows, m, b["capital0"])
        h, band = band_for(bands, m, weeks)
        if band:
            r, d = band["ret_pct"], band["mdd_pct"]
            exp_r = f"{_q(r, 5)} / {_q(r, 50)} / {_q(r, 95)} (h={h})"
            exp_d = f"{_q(d, 50)} / {_q(d, 5)}"
        else:
            exp_r = exp_d = "n/a"
        L.append(f"| {m} | {_f(b['capital0'], 0)} | {_f(eq)} | {_f(ret)} | {_f(mdd)} ({_f(100 * b['mdd'])}) | "
                 f"{_f(100 * e.get('dd', 0.0))} | "
                 f"{_f(-b['funding_paid'])} | {_f(-b['slip_paid_mid'])} | {b['fills']} | {_f(b['traded_usd'], 0)} | "
                 f"{b['below_min']} | {exp_r} | {exp_d} | {verdict(ret, mdd, band)} |")
    L.append("\nFunding and slippage are shown as P&L (negative = paid). Return includes both. The band is from the "
             "backtest on Binance prices since 2022 with the research's slippage estimate; the paper books trade Lighter "
             "prices with real book-walk fills. h = weeks since the start, rounded (1 to 12). The verdict uses the "
             "daily-close drawdown, as the band does.\n")
    # weekly equity
    L.append("## Week by week\n")
    weekly: dict[str, dict[str, float]] = {}
    for r in eq_rows:
        wk = datetime.fromtimestamp(r["t"], timezone.utc).strftime("%G-W%V")
        for m, v in (r.get("books") or {}).items():
            weekly.setdefault(wk, {})[m] = v["equity"]
    menus = list(st["books"])
    L.append("| ISO week | " + " | ".join(f"{m} equity $ | {m} week %" for m in menus) + " |")
    L.append("|---|" + "---|---|" * len(menus))
    prev = {m: st["books"][m]["capital0"] for m in menus}
    for wk in sorted(weekly):
        cells = []
        for m in menus:
            e = weekly[wk].get(m)
            cells += [_f(e), _f(100 * (e / prev[m] - 1.0)) if e else "n/a"]
            if e:
                prev[m] = e
        L.append(f"| {wk} | " + " | ".join(cells) + " |")
    # fills
    L.append("\n## Paper fills vs the research's slippage estimate\n")
    L.append("| book | asset | fills | net $ traded | gross $ (before netting) | slippage vs mid, bps ($-weighted) | median | worst | "
             "vs bar open, bps (mean of on-time fills) | research estimate, bps | book too thin |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for m in menus:
        for a in T.ASSETS:
            fs = [x for x in fills if x.get("menu") == m and x.get("sym") == a]
            if not fs:
                L.append(f"| {m} | {a} | 0 | 0 | 0 | n/a | n/a | n/a | n/a | {T.RESEARCH_SLIP_BPS[a]} | 0 |")
                continue
            usd = sum(x["usd"] for x in fs)
            w = sum(x["slip_mid_bps"] * x["usd"] for x in fs) / usd if usd else float("nan")
            med = statistics.median(x["slip_mid_bps"] for x in fs)
            worst = max(x["slip_mid_bps"] for x in fs)
            so = [x["slip_open_bps"] for x in fs if x.get("slip_open_bps") is not None and x.get("delay_s", 0) <= ON_TIME_S]
            L.append(f"| {m} | {a} | {len(fs)} | {_f(usd, 0)} | {_f(sum(x.get('gross_usd', x['usd']) for x in fs), 0)} | "
                     f"{_f(w)} | {_f(med)} | {_f(worst)} | {_f(sum(so) / len(so)) if so else 'n/a'} | "
                     f"{T.RESEARCH_SLIP_BPS[a]} | {sum(1 for x in fs if x.get('depth_short'))} |")
    L.append("\nSlippage vs mid = what a market order paid over the mid when it walked the live book (half-spread + impact), "
             "the quantity the research estimated. Vs bar open also includes the move between the bar's first trade and "
             "our fill (the research traded exactly at the open); it counts only fills within 10 min of the open.\n")
    # exposure
    L.append("## Exposure now\n")
    L.append("| book | " + " | ".join(f"{a} net weight" for a in T.ASSETS) + " |")
    L.append("|---|" + "---|" * len(T.ASSETS))
    for m in menus:
        nw = last_eq.get(m, {}).get("net_weight", {})
        L.append(f"| {m} | " + " | ".join(_f(nw.get(a), 3) for a in T.ASSETS) + " |")
    return "\n".join(L) + "\n"


def write_report(folder: str | Path, bands_path: str | Path | None = None, now: float | None = None) -> Path:
    folder = Path(folder)
    bp = Path(bands_path) if bands_path else BANDS
    bands = json.loads(bp.read_text()) if bp.exists() else {}
    text = build(folder, bands, now)
    day = datetime.fromtimestamp(now or time.time(), timezone.utc).strftime("%Y-%m-%d")
    out = folder / f"report-{day}.md"
    out.write_text(text, encoding="utf-8")
    (folder / "report-latest.md").write_text(text, encoding="utf-8")
    return out
