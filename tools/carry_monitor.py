"""Read-only monitor for the same-venue spot + perp carry (research/recheck-top-setups.md, Claim B: hold spot, short the
same asset's perp on the same venue, receive funding; about 5-7 %/yr on BTC/ETH). Public endpoints only: no keys, no
account, no orders. Manual setup steps: docs/carry-setup.md.

    .venv\\Scripts\\python.exe tools\\carry_monitor.py            one pass: fetch, write the status files, print them
    .venv\\Scripts\\pythonw.exe tools\\carry_monitor.py --loop    hourly at HH:05 UTC (Explorer: lbot-carry-monitor.lnk)
    .venv\\Scripts\\python.exe tools\\carry_monitor.py --accept [lighter|extended]   take the current collateral
                                                                 parameters (of one venue, default both) as the new
                                                                 baseline, after you have read the change

Funding (hourly records, last 30 days): Lighter BTC and ETH perps (`fundings`: `rate` is percent per hour, direction
long = longs pay) and Extended BTC-USD and ETH-USD (`info/<market>/funding`: `f` is a fraction per hour, positive = longs
pay). Carry of the short perp = mean hourly rate x 8,760, in %/yr, over the last 7 and 30 days (positive = the short
receives). Lighter has no BTC spot (BTC is not in assetDetails), so its BTC line is information only.

Collateral parameters (what an alert compares against the baseline):
  Lighter  assetDetails, ETH and USDC: margin_mode, loan_to_value, liquidation_threshold, liquidation_factor,
           liquidation_fee, user_supply_cap, global_supply_cap
  Extended info/assets, BTCSPOT (cirBTC), ETHSPOT (wETH), USD: canBeUsedAsCollateral, isActive, riskFactors (haircut),
           availableForTradeFactors (contribution factor)

Writes logs/carry/status.txt (line 1 is the alert line: "ALERT ...", "WARN ..." or "OK ..."), status.json,
history.jsonl (one row per pass) and baseline.json. ALERT when a 7-day carry is negative or a collateral parameter
differs from the baseline; WARN when a venue did not answer or its funding record has gaps.
The loop runs at below-normal priority and skips a pass while available memory is < 700 MB (tries again in 5 min).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lbot.hostguard import MIN_AVAIL_MB, Http, avail_mb, set_below_normal  # noqa: E402

LIGHTER = "https://mainnet.zklighter.elliot.ai"
EXTENDED = "https://api.starknet.extended.exchange"
LIGHTER_PERPS = {"BTC": 1, "ETH": 0}            # mainnet market ids (the bot's sentinels)
EXTENDED_PERPS = {"BTC": "BTC-USD", "ETH": "ETH-USD"}
LIGHTER_COLLATERAL = ("ETH", "USDC")
LIGHTER_KEYS = ("margin_mode", "loan_to_value", "liquidation_threshold", "liquidation_factor", "liquidation_fee",
                "user_supply_cap", "global_supply_cap")
EXTENDED_COLLATERAL = ("BTCSPOT", "ETHSPOT", "USD")
EXTENDED_KEYS = ("canBeUsedAsCollateral", "isActive", "riskFactors", "availableForTradeFactors")
SPOT_LEG = {("lighter", "ETH"): "ETH spot (UTA)", ("lighter", "BTC"): "none: no BTC spot on Lighter",
            ("extended", "BTC"): "BTCSPOT (cirBTC)", ("extended", "ETH"): "ETHSPOT (wETH)"}
CARRY_LEGS = {("lighter", "ETH"), ("extended", "BTC"), ("extended", "ETH")}  # legs with a spot asset to hold
HOUR = 3600
OUT = ROOT / "logs" / "carry"


# ---- fetch ----------------------------------------------------------------------------------------------------------------
def lighter_funding(http, market_id: int, now: int, days: int = 30) -> list[tuple[int, float]]:
    """[(ts_s, rate per hour as a fraction, + = longs pay)], oldest first."""
    out: dict[int, float] = {}
    end, start = now, now - days * 86400
    for _ in range(4):
        r = http.get("/api/v1/fundings", {"market_id": market_id, "resolution": "1h", "start_timestamp": start,
                                          "end_timestamp": end, "count_back": 750})
        fs = r.get("fundings") or []
        for x in fs:
            ts = int(x["timestamp"])
            if ts >= start:
                out[ts] = (1.0 if x.get("direction") == "long" else -1.0) * float(x["rate"]) / 100.0
        if not fs:
            break
        first = min(int(x["timestamp"]) for x in fs)
        if first <= start or first >= end:
            break
        end = first - 1
    return sorted(out.items())


def extended_funding(http, market: str, now: int, days: int = 30) -> list[tuple[int, float]]:
    out: dict[int, float] = {}
    end, start = now * 1000, (now - days * 86400) * 1000
    for _ in range(4):
        r = http.get(f"/api/v1/info/{market}/funding", {"startTime": start, "endTime": end, "limit": 1000})
        rows = r.get("data") or []
        for x in rows:
            ts = int(x["T"]) // 1000
            out[(ts // HOUR) * HOUR] = float(x["f"])      # stamped a few hundred ms after the hour
        if not rows:
            break
        first = min(int(x["T"]) for x in rows)
        if first <= start or first >= end:
            break
        end = first - 1
    return sorted(out.items())


def lighter_collateral(http) -> dict[str, dict]:
    det = {d["symbol"]: d for d in http.get("/api/v1/assetDetails").get("asset_details", [])}
    return {s: ({k: det[s].get(k) for k in LIGHTER_KEYS} if s in det else {"listed": False}) for s in LIGHTER_COLLATERAL}


def extended_collateral(http) -> dict[str, dict]:
    det = {d["name"]: d for d in http.get("/api/v1/info/assets").get("data", [])}
    out = {}
    for s in EXTENDED_COLLATERAL:
        d = det.get(s)
        out[s] = {k: d.get(k) for k in EXTENDED_KEYS} | {"uiName": d.get("uiName")} if d else {"listed": False}
    return out


# ---- carry ----------------------------------------------------------------------------------------------------------------
def carry(rows: list[tuple[int, float]], now: int, days: int) -> dict:
    """Annualised carry of a short perp (%/yr) over the last `days`: mean hourly rate x 8,760 x 100."""
    lo = now - days * 86400
    xs = [r for ts, r in rows if ts > lo]
    if not xs:
        return {"apr_pct": None, "hours": 0, "coverage": 0.0, "neg_hours_pct": None}
    return {"apr_pct": round(100 * 8760 * sum(xs) / len(xs), 3), "hours": len(xs),
            "coverage": round(len(xs) / (days * 24), 3), "neg_hours_pct": round(100 * sum(1 for x in xs if x < 0) / len(xs), 1)}


def diff(base, cur, path="") -> list[str]:
    """Human-readable differences between two parameter trees."""
    if isinstance(base, dict) and isinstance(cur, dict):
        out = []
        for k in sorted(set(base) | set(cur)):
            out += diff(base.get(k), cur.get(k), f"{path} {k}".strip())
        return out
    return [] if base == cur else [f"{path}: {base} -> {cur}"]


def run_pass(http_l, http_e, folder: Path, now: int | None = None, accept: str | None = None) -> dict:
    """One pass. accept: None, "all", "lighter" or "extended" (re-baseline that venue's collateral parameters)."""
    now = int(now or time.time())
    folder.mkdir(parents=True, exist_ok=True)
    legs, warns, coll = {}, [], {}
    for venue, perps, fetch in (("lighter", LIGHTER_PERPS, lambda m: lighter_funding(http_l, m, now)),
                                ("extended", EXTENDED_PERPS, lambda m: extended_funding(http_e, m, now))):
        for asset, mkt in perps.items():
            try:
                rows = fetch(mkt)
            except Exception as e:  # noqa: BLE001 - one venue down must not stop the other's line
                warns.append(f"{venue} {asset} funding: no answer ({str(e)[:80]})")
                continue
            c7, c30 = carry(rows, now, 7), carry(rows, now, 30)
            last = rows[-1] if rows else None
            legs[f"{venue} {asset}"] = {"venue": venue, "asset": asset, "spot_leg": SPOT_LEG[(venue, asset)],
                                        "carry_7d": c7, "carry_30d": c30, "carry_24h": carry(rows, now, 1),
                                        "last_rate_1h": last[1] if last else None, "last_ts": last[0] if last else None}
            if c7["coverage"] < 0.95:
                warns.append(f"{venue} {asset}: only {c7['hours']} of 168 hourly funding records in the last 7 days")
            if last and now - last[0] > 3 * HOUR:
                warns.append(f"{venue} {asset}: last funding record {(now - last[0]) / 3600:.1f} h old")
    for venue, fn in (("lighter", lambda: lighter_collateral(http_l)), ("extended", lambda: extended_collateral(http_e))):
        try:
            coll[venue] = fn()
        except Exception as e:  # noqa: BLE001
            warns.append(f"{venue} collateral parameters: no answer ({str(e)[:80]})")
    bpath = folder / "baseline.json"
    base = json.loads(bpath.read_text()) if bpath.exists() else {}
    notes = []
    for venue in ("lighter", "extended"):
        wanted = accept in ("all", venue)
        if venue not in coll:
            if wanted:
                warns.append(f"{venue}: NOT accepted (no answer); run --accept {venue} again")
            continue
        if wanted or venue not in base:
            notes.append(f"{venue} baseline {'accepted' if wanted else 'set (first answer)'}")
            base[venue] = {"params": coll[venue], "since": now}
    bpath.write_text(json.dumps(base, indent=1))
    alerts = []
    for name, leg in legs.items():
        a = leg["carry_7d"]["apr_pct"]
        if a is not None and a < 0 and (leg["venue"], leg["asset"]) in CARRY_LEGS:
            alerts.append(f"{name} 7-day carry {a:+.2f} %/yr (negative: the short perp is paying)")
        elif a is not None and a < 0:
            warns.append(f"{name} 7-day funding {a:+.2f} %/yr (no spot leg on this venue: information only)")
    changes = {v: diff(base[v]["params"], coll[v]) for v in coll if v in base}
    for v, ch in changes.items():
        for c in ch:
            alerts.append(f"{v} collateral changed: {c}")
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    c7 = ", ".join(f"{n} {l['carry_7d']['apr_pct']:+.1f}" for n, l in legs.items() if l["carry_7d"]["apr_pct"] is not None)
    if alerts:
        line = f"ALERT {stamp}: " + "; ".join(alerts)
    elif warns:
        line = f"WARN {stamp}: " + "; ".join(warns)
    else:
        line = f"OK {stamp}: 7-day carry %/yr {c7}; collateral " + ("; ".join(notes) if notes else "unchanged")
    status = {"t": now, "line": line, "alerts": alerts, "warnings": warns, "notes": notes, "legs": legs, "collateral": coll,
              "baseline_since": {v: b["since"] for v, b in base.items()}}
    (folder / "status.json").write_text(json.dumps(status, indent=1))
    (folder / "status.txt").write_text(render(status), encoding="utf-8")
    with open(folder / "history.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": now, "line": line[:300], "carry": {n: {"7d": l["carry_7d"]["apr_pct"], "30d": l["carry_30d"]["apr_pct"]}
                                                                    for n, l in legs.items()}, "n_alerts": len(alerts)}) + "\n")
    return status


def _f(x, n=2):
    return "n/a" if x is None else f"{x:+.{n}f}"


def render(st: dict) -> str:
    L = [st["line"], "", "| venue / asset | spot leg | carry 7 d %/yr | carry 30 d %/yr | last 24 h %/yr | hours < 0 (7 d) % | last hourly rate |",
         "|---|---|---|---|---|---|---|"]
    for n, l in st["legs"].items():
        last = "n/a" if l["last_rate_1h"] is None else f"{100 * l['last_rate_1h']:.5f} %/h"
        L.append(f"| {n} | {l['spot_leg']} | {_f(l['carry_7d']['apr_pct'])} | {_f(l['carry_30d']['apr_pct'])} | "
                 f"{_f(l['carry_24h']['apr_pct'])} | {l['carry_7d']['neg_hours_pct']} | {last} |")
    L += ["", "Collateral parameters now (an alert fires when one differs from logs/carry/baseline.json; accept with --accept):"]
    for v, params in st["collateral"].items():
        for a, p in params.items():
            L.append(f"- {v} {a}: " + ", ".join(f"{k}={p[k]}" for k in p))
    for w in st["warnings"]:
        L.append(f"- warning: {w}")
    for n in st.get("notes") or []:
        L.append(f"- note: {n}")
    return "\n".join(L) + "\n"


def mark_stale(folder: Path, reason: str, now: float | None = None) -> None:
    """A skipped or failed pass: line 1 becomes a WARN that names the reason and keeps the last good line; the last
    table stays below it (status.json gets the same note, history.jsonl a row)."""
    now = now or time.time()
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    try:
        st = json.loads((folder / "status.json").read_text())
    except (OSError, ValueError):
        st = None
    prev = (st or {}).get("line", "no earlier pass")
    prev = prev.split(" | last good: ", 1)[-1] if prev.startswith("WARN") and "last good: " in prev else prev
    line = f"WARN {stamp}: {reason} | last good: {prev}"
    if st is not None:
        st["line"], st["stale_since"] = line, st.get("stale_since") or now
        (folder / "status.json").write_text(json.dumps(st, indent=1))
        (folder / "status.txt").write_text(render(st), encoding="utf-8")
    else:
        (folder / "status.txt").write_text(line + "\n", encoding="utf-8")
    with open(folder / "history.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"t": int(now), "line": line[:300], "skipped": reason}) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", action="store_true", help="hourly at HH:05 UTC until a STOP file appears in --folder")
    ap.add_argument("--accept", nargs="?", const="all", choices=("all", "lighter", "extended"),
                    help="take the current collateral parameters (one venue or all) as the baseline")
    ap.add_argument("--folder", default=str(OUT))
    a = ap.parse_args()
    folder = Path(a.folder)
    hl, he = Http(LIGHTER), Http(EXTENDED)
    if not a.loop:
        st = run_pass(hl, he, folder, accept=a.accept)
        print(render(st))
        return 1 if st["alerts"] else 0
    from lbot import singleton
    if not singleton.acquire("Global\\lbot-carry-monitor"):
        return 2
    set_below_normal()
    folder.mkdir(parents=True, exist_ok=True)
    next_at = 0.0
    while not (folder / "STOP").exists():
        now = time.time()
        if now >= next_at:
            mb = avail_mb()
            if mb is not None and mb < MIN_AVAIL_MB:
                mark_stale(folder, f"pass skipped: free memory {mb:.0f} MB < {MIN_AVAIL_MB} MB (retry in 5 min)")
                next_at = now + 300
            else:
                try:
                    run_pass(hl, he, folder)
                    next_at = (int(now // HOUR) + 1) * HOUR + 300
                except Exception as e:  # noqa: BLE001 - keep the monitor alive; retry in 5 min
                    mark_stale(folder, f"pass failed: {str(e)[:200]}")
                    next_at = now + 300
        time.sleep(30)
    return 0


if __name__ == "__main__":
    sys.exit(main())
