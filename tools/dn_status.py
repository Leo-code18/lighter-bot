r"""Read-only status of the pair bot, for the hourly monitor agent (docs/delta-neutral-monitor.md).

Reads only files the bot writes (log, journal, summary) and PUBLIC market data (TxFlow, Hyperliquid, Binance).
It never writes to the bot's console channel, so it cannot pause, resume or trade anything.

    .venv\\Scripts\\python.exe tools\\dn_status.py [--channel dn-live] [--json]

Prints one status line and a list of alerts (exit 1 if any alert).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEAD = {"Content-Type": "application/json", "User-Agent": "lbot-dn-status/1"}
TX_IDS = {"BTC": "1", "ETH": "2", "SOL": "13"}
BN = {"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT"}


def _get(url: str, body: dict | None = None, extra: dict | None = None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={**HEAD, **(extra or {})})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def journal(channel: str, hours: float = 26.0) -> list[dict]:
    folder = ROOT / "logs" / channel
    cut = time.time() - hours * 3600
    out = []
    for f in sorted(folder.glob("dn-*.jsonl"))[-3:]:
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("t", 0) >= cut:
                out.append(r)
    return out


def market_sanity() -> dict:
    """TxFlow and hedge-venue (Lighter-RH) mids against Binance (USDT): both should sit a steady few bps apart."""
    out = {}
    try:
        from dn_costmodel import lighter_rh
        rh = lighter_rh()
        for s, i in TX_IDS.items():
            t = _get("https://rpc.txflow.com/info", {"type": "activeAssetCtx", "coin": i},
                     {"x-api-version": "2026-08-16"})["data"]
            b = _get(f"https://api.binance.com/api/v3/ticker/bookTicker?symbol={BN[s]}")
            bmid = (float(b["bidPrice"]) + float(b["askPrice"])) / 2
            tmid = float(t["nodeCtx"]["midPx"])
            hmid = rh[s]["mid"]
            out[s] = {"tx_vs_binance_bps": round((tmid / bmid - 1) * 1e4, 1),
                      "hl_vs_binance_bps": round((hmid / bmid - 1) * 1e4, 1),
                      "tx_funding_pct_h": float(t["nodeCtx"]["funding"]),
                      "hl_funding_pct_h": round(rh[s]["funding_pct_h"], 6)}
    except Exception as e:  # noqa: BLE001 - report, do not crash the monitor
        out["error"] = repr(e)[:200]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", default="dn-live")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-hold-h", type=float, default=1.0)
    ap.add_argument("--max-round-trips", type=int, default=3, help="per market per 26 h before it alerts")
    a = ap.parse_args(argv)
    ch = a.channel
    alerts: list[str] = []
    log = ROOT / "logs" / f"bot-{ch}.log"
    age = time.time() - log.stat().st_mtime if log.exists() else None
    if age is None or age > 120:
        alerts.append(f"bot log silent {age if age is None else round(age)} s (down, hung, or the laptop slept)")
    last = ""
    if log.exists():
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
        status = [x for x in lines if " | " in x and "lbot.dn:" in x]
        last = status[-1].split("lbot.dn: ", 1)[-1] if status else ""
        for x in lines[-200:]:
            for key in ("LEGGING", "LIQUIDATION DISTANCE", "OUTAGE", "STOP:", "HALT", "PAUSED", "NAKED"):
                if key in x:
                    alerts.append(x.split(": ", 1)[-1][:160])
                    break
    recs = journal(ch)
    fills = [r for r in recs if r.get("kind") == "fill"]
    starts = [r for r in recs if r.get("kind") == "start"]
    # cycling check: a TxFlow position reversed (a fill against the position) sooner than the min hold
    quick = 0
    last_open: dict[str, float] = {}
    for f in fills:
        if f.get("leg") != "txflow":
            continue
        pos = f.get("pos", 0.0)
        side_sign = 1 if f.get("side") == "buy" else -1
        before = pos - side_sign * f.get("sz", 0.0)
        if before == 0 or (before > 0) == (side_sign > 0):
            last_open[f["sym"]] = f["t"]                 # the latest increase starts the clock
        else:
            t0 = last_open.get(f["sym"])
            if t0 is not None and f["t"] - t0 < a.min_hold_h * 3600:
                quick += 1
            if pos == 0:
                last_open.pop(f["sym"], None)
    if quick:
        alerts.append(f"{quick} TxFlow reductions within {a.min_hold_h} h of opening (check: legging or liquidation guard?)")
    # loop 3, compliance: self-trades, blocked self-cross attempts, ghost hedges, round trips per market
    selftrades = [r for r in recs if r.get("kind") == "self_trade"]
    if selftrades:
        alerts.append(f"SELF-TRADE on TxFlow: {len(selftrades)} in 26 h (bot paused itself): {selftrades[-1]}")
    xvetoes = [r for r in recs if r.get("kind") == "veto" and r.get("reason") == "self-cross"]
    if xvetoes:
        alerts.append(f"{len(xvetoes)} order(s) refused for self-cross in 26 h (the gate held; find out why they were tried)")
    ghosts = [r for r in recs if r.get("kind") == "stale_hedge"]
    if ghosts:
        alerts.append(f"{len(ghosts)} hedge(s) stuck 'in flight' (ghost orders): check the hedge venue")
    trips: dict[str, int] = {}
    for f in fills:
        if f.get("leg") == "txflow" and abs(f.get("pos", 1.0)) < 1e-12:
            trips[f["sym"]] = trips.get(f["sym"], 0) + 1          # a market taken back to flat
    for sym, n in trips.items():
        if n > a.max_round_trips:
            alerts.append(f"{sym}: {n} open-to-flat round trips in 26 h (> {a.max_round_trips}): possible cycling")
    tunes = [r for r in recs if r.get("kind") in ("tune", "tune_revert")]
    flattens = [r for r in recs if r.get("kind") in ("leg_flatten", "outage_flatten", "delever_urgent")]
    if flattens:
        alerts.append(f"{len(flattens)} forced (taker) reductions in the last 26 h: {[r['kind'] for r in flattens][-5:]}")
    delevers = [r for r in recs if r.get("kind") == "delever"]
    if delevers:
        x = delevers[-1]
        alerts.append(f"{len(delevers)} auto-deleverage trim(s) in 26 h; last: {x.get('leg')} {x.get('sym')} "
                      f"{x.get('distance_pct')}% to liquidation < T {x.get('threshold_pct')}%, x{x.get('factor')}")
    col = [r for r in recs if r.get("kind") in ("collateral_alert", "collateral_ok")]
    if col and col[-1]["kind"] == "collateral_alert":
        c = col[-1]
        alerts.append(f"COLLATERAL: move about ${c.get('usd')} from {c.get('from')} to {c.get('to')} "
                      f"(free margin %: {c.get('free_pct')}); transfers are manual")
    for kind, what in (("ghost_hedge", "maker hedge(s) stuck 'cancelling' (treated as gone)"),
                       ("budget_wait", "send(s) deferred by Lighter's 60/min request budget"),
                       ("activity_short", "activity-floor shortfall(s): no carry-backed trade available")):
        n = sum(1 for r in recs if r.get("kind") == kind)
        if n:
            alerts.append(f"{n} {what} in 26 h")
    sanity = market_sanity()
    for s, v in sanity.items():
        if s != "error" and (abs(v["tx_vs_binance_bps"]) > 40 or abs(v["hl_vs_binance_bps"]) > 40):
            alerts.append(f"{s} price far from Binance: {v}")
    if "error" in sanity:
        alerts.append(f"public data read failed: {sanity['error']}")
    vol = sum(f["px"] * f["sz"] for f in fills if f.get("leg") == "txflow")
    fees = sum(f.get("fee", 0.0) for f in fills)
    accounts = sorted({f"{r.get('env')}:{r.get('tx_account')}/{r.get('hedge_env')}:{r.get('hl_account')}"
                       for r in starts})
    if len({(r.get("tx_account"), r.get("hl_account")) for r in starts if r.get("tx_account")}) > 1:
        alerts.append(f"more than one account pair in 26 h: {accounts}")
    out = {"channel": ch, "log_age_s": None if age is None else round(age), "status": last,
           "fills_26h": len(fills), "txflow_volume_26h": round(vol, 2), "fees_26h": round(fees, 4),
           "envs_seen": accounts, "round_trips_26h": trips,
           "tuning_changes_26h": [{k: t.get(k) for k in ("knob", "from", "to", "reason")} for t in tunes][-10:],
           "market": sanity, "alerts": alerts}
    if a.json:
        print(json.dumps(out, indent=1))
    else:
        print(f"{ch}: log {out['log_age_s']} s old | fills 26h {len(fills)} | TxFlow vol ${vol:,.0f} | fees ${fees:.2f}"
              f" | alerts {len(alerts)}")
        print(last)
        for t in tunes[-5:]:
            print(f"tuning: {t.get('knob')} {t.get('from')} -> {t.get('to')} ({t.get('reason')})")
        for x in alerts:
            print("ALERT:", x)
    return 1 if alerts else 0


if __name__ == "__main__":
    sys.exit(main())
