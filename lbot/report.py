"""Paper-run reporting from the journal (logs/paper/<engine>-YYYYMMDD.jsonl)."""
from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path


def _events(folder: Path, engine: str) -> list[dict]:
    out: list[dict] = []
    for f in sorted(folder.glob(f"{engine}-*.jsonl")):
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    return out


def engines_in(folder: Path) -> list[str]:
    names = set()
    for f in folder.glob("*-????????.jsonl"):
        names.add(f.name.rsplit("-", 1)[0])
    names.discard("app")
    return sorted(names)


def summarize(events: list[dict], since: float | None = None) -> dict:
    ev = [e for e in events if since is None or e["t"] >= since]
    if not ev:
        return {}
    starts = [e for e in ev if e["kind"] == "start"]
    t0 = starts[-1]["t"] if starts else ev[0]["t"]
    ev = [e for e in ev if e["t"] >= t0]
    t1 = ev[-1]["t"]
    # active time: status lines land every 30 s, so a longer silence is the machine asleep or the bot
    # down; those stretches are not counted (and are reported)
    stamps = sorted(e["t"] for e in ev if e["kind"] in ("start", "status", "stop"))
    active, gaps = 0.0, []
    for a, b in zip(stamps, stamps[1:]):
        if b - a <= 120:
            active += b - a
        else:
            gaps.append(round((b - a) / 60, 1))
    hours = max(1e-9, (active if stamps else t1 - t0) / 3600)
    fills = [e for e in ev if e["kind"] == "fill"]
    maker = [f for f in fills if f.get("maker", True)]
    status = [e for e in ev if e["kind"] in ("status", "stop") and "pnl_net" in e]
    vol = sum(f["usd"] for f in fills)
    by_sym: dict[str, dict] = defaultdict(lambda: {"fills": 0, "buys": 0, "sells": 0, "usd": 0.0})
    for f in fills:
        d = by_sym[f["sym"]]
        d["fills"] += 1
        d["buys" if f["side"] == "buy" else "sells"] += 1
        d["usd"] += f["usd"]
    edges = [f["edge_bps"] for f in maker if f.get("edge_bps") is not None]
    mo: dict[int, list[float]] = defaultdict(list)
    for e in ev:
        if e["kind"] == "markout":
            mo[int(e["h"])].append(e["bps"])
    pnl_series = [(e["t"], e["pnl_net"]) for e in status]
    pnl_final = pnl_series[-1][1] if pnl_series else 0.0
    peak, mdd = 0.0, 0.0
    for _, p in pnl_series:
        peak = max(peak, p)
        mdd = max(mdd, peak - p)
    inv_samples: dict[str, list[float]] = defaultdict(list)
    for e in status:
        for s, v in (e.get("inv_usd") or {}).items():
            inv_samples[s].append(v)
    last = status[-1] if status else {}
    return {
        "hours": hours,
        "gaps_min": gaps,
        "fills": len(fills),
        "fills_per_hour": len(fills) / hours,
        "buys": sum(1 for f in fills if f["side"] == "buy"),
        "sells": sum(1 for f in fills if f["side"] == "sell"),
        "volume_usd": vol,
        "volume_per_day": vol / hours * 24,
        "pnl_net": pnl_final,
        "pnl_per_day": pnl_final / hours * 24,
        "max_drawdown": mdd,
        "pnl_bps_of_volume": (pnl_final / vol * 1e4) if vol else None,
        "edge_bps_mean": statistics.fmean(edges) if edges else None,
        "markout_bps": {h: (statistics.fmean(v), len(v)) for h, v in sorted(mo.items())},
        "by_symbol": dict(by_sym),
        "inv": {s: {"min": min(v), "max": max(v), "mean_abs": statistics.fmean(abs(x) for x in v)}
                for s, v in inv_samples.items()},
        "up_pct": last.get("up_pct"),
        "sent": last.get("sent"),
        "vetoes": last.get("vetoes"),
        "deferred": last.get("deferred"),
        "req_used_60s_last": last.get("req_used_60s"),
        "equity_last": last.get("equity"),
    }


def _fmt(x, nd=2):
    return "-" if x is None else f"{x:,.{nd}f}"


def render_md(name: str, s: dict) -> str:
    if not s:
        return f"### {name}\n(no events)\n"
    lines = [f"### {name}", "",
             "| metric | value |", "|---|---|",
             f"| active run length (h) | {_fmt(s['hours'])}"
             + (f" (excluded gaps, min: {s['gaps_min']})" if s.get('gaps_min') else "") + " |",
             f"| fills (buys / sells) | {s['fills']} ({s['buys']} / {s['sells']}) |",
             f"| fills per hour | {_fmt(s['fills_per_hour'])} |",
             f"| filled volume (USD) | {_fmt(s['volume_usd'])} |",
             f"| estimated volume per day (USD) | {_fmt(s['volume_per_day'], 0)} |",
             f"| net P&L (USD, marked to mid) | {_fmt(s['pnl_net'], 3)} |",
             f"| P&L per day (USD, extrapolated) | {_fmt(s['pnl_per_day'], 2)} |",
             f"| max drawdown (USD) | {_fmt(s['max_drawdown'], 3)} |",
             f"| P&L per $1M volume (USD) | {_fmt(None if s['pnl_bps_of_volume'] is None else s['pnl_bps_of_volume'] * 100, 0)} |",
             f"| mean edge vs fair at fill (bps) | {_fmt(s['edge_bps_mean'], 2)} |"]
    for h, (m, n) in s["markout_bps"].items():
        lines.append(f"| mean mark-out {h}s (bps, n={n}) | {_fmt(m, 2)} |")
    lines += ["", "| market | fills | buys | sells | volume USD | inv min | inv max | mean abs inv | quoted both sides % |",
              "|---|---|---|---|---|---|---|---|---|"]
    for sym, d in sorted(s["by_symbol"].items()):
        inv = s["inv"].get(sym, {})
        lines.append(f"| {sym} | {d['fills']} | {d['buys']} | {d['sells']} | {_fmt(d['usd'])} | "
                     f"{_fmt(inv.get('min'), 1)} | {_fmt(inv.get('max'), 1)} | {_fmt(inv.get('mean_abs'), 1)} | "
                     f"{_fmt((s['up_pct'] or {}).get(sym), 1)} |")
    for sym in s["inv"]:
        if sym not in s["by_symbol"]:
            inv = s["inv"][sym]
            lines.append(f"| {sym} | 0 | 0 | 0 | 0 | {_fmt(inv['min'], 1)} | {_fmt(inv['max'], 1)} | - | "
                         f"{_fmt((s['up_pct'] or {}).get(sym), 1)} |")
    lines += ["", f"ops sent: {s['sent']}, vetoes: {s['vetoes']}, budget-deferred rounds: {s['deferred']}", ""]
    return "\n".join(lines)


def write_paper_summary(app, final: bool = False) -> None:
    folder = app.paper_dir
    parts = []
    allsum = {}
    for name in app.engines:
        s = summarize(_events(folder, name))
        allsum[name] = s
        parts.append(render_md(name, s))
    (folder / "summary.md").write_text(
        f"# Paper summary ({'final' if final else 'running'})\n\n" + "\n".join(parts), encoding="utf-8")
    (folder / "summary.json").write_text(json.dumps(allsum, indent=1, default=str), encoding="utf-8")


def report_cli(cfg: dict, folder: str, engine: str | None) -> int:
    p = Path(folder)
    if not p.is_absolute():
        p = Path(cfg["_root"]) / p
    names = [engine] if engine else engines_in(p)
    if not names:
        print(f"no journals in {p}")
        return 1
    for n in names:
        print(render_md(n, summarize(_events(p, n))))
    return 0
