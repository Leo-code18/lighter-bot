"""Cost per TxFlow point for the delta-neutral pair, at three turnover settings.

Reads public data only (TxFlow /info, Hyperliquid /info; no account, no key) and prints markdown tables:
live funding and basis per market, platform totals, and the cost-per-point estimate.

    .venv\\Scripts\\python.exe tools\\dn_costmodel.py [--notional 3000] [--legging-bps 1.0]

Points model (TxFlow publishes no formula): 1,250,000 trader points a week are shared by "quality" across
volume, open interest, activity over time, fees paid and TVL. Three single-factor shares bracket it:
  volume  our TxFlow volume / platform volume
  OI      our TxFlow notional held / platform open interest
  fees    our TxFlow fees / platform fees (platform fees ~ volume x platform_fee_bps)
`blend` is their plain average. Farming-flagged activity earns 0; the scoring is said to favour smaller
traders (concave), which would raise our share. Both are outside this model.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TX = "https://rpc.txflow.com/info"
HL = "https://api.hyperliquid.xyz/info"
RH = "https://api.rh.lighter.xyz"                              # Lighter on Robinhood Chain (the default hedge)
RH_IDS = {"ETH": 0, "BTC": 1, "SOL": 3}
TX_IDS = {"BTC": "1", "ETH": "2", "SOL": "13"}
POOL = 1_250_000
HEAD = {"Content-Type": "application/json", "User-Agent": "lbot-dn-costmodel/1"}

# turnover presets: round trips (open + close of the full leg) per week, and what drives them
TURNOVER = {
    "hold":   (1.0, "rotate only when the carry ranking or a funding flip pays after costs"),
    "daily":  (7.0, "re-select once a day; resize to target"),
    "active": (21.0, "re-select every 8 h"),
}


def post(url: str, body: dict, extra: dict | None = None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={**HEAD, **(extra or {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def tx_info(body: dict):
    d = post(TX, body, {"x-api-version": "2026-08-16"})
    if not d.get("success"):
        raise RuntimeError(f"txflow /info {body.get('type')}: {d}")
    return d["data"]


def snapshot() -> dict:
    uni = tx_info({"type": "perpMeta"})["universe"]
    vol = oi = 0.0
    for u in uni:
        try:
            d = tx_info({"type": "activeAssetCtx", "coin": str(u["index"])})
        except Exception:  # noqa: BLE001 - a delisted row must not stop the totals
            continue
        vol += float(d.get("dayNtlVlm") or 0)
        oi += float(d.get("openInterest") or 0) * float(d.get("markPx") or 0)
        time.sleep(0.03)
    tx = {s: tx_info({"type": "activeAssetCtx", "coin": i}) for s, i in TX_IDS.items()}
    meta, ctx = post(HL, {"type": "metaAndAssetCtxs"})
    hl = {a["name"]: ctx[j] for j, a in enumerate(meta["universe"]) if a["name"] in TX_IDS}
    now = int(time.time() * 1000)
    hist = {}
    for s in TX_IDS:
        rows = post(HL, {"type": "fundingHistory", "coin": s, "startTime": now - 14 * 86_400_000})
        hist[s] = [float(r["fundingRate"]) * 100 for r in rows]
    return {"tx_vol_24h": vol, "tx_oi": oi, "tx": tx, "hl": hl, "hl_hist": hist, "rh": lighter_rh(), "t": time.time()}


def get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": HEAD["User-Agent"]})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def lighter_rh() -> dict:
    """Lighter-RH per market: funding in %/h (the funding-rates endpoint reports an 8 h fraction) and the mid."""
    out = {}
    rates = {r["symbol"]: float(r["rate"]) for r in get(RH + "/api/v1/funding-rates").get("funding_rates", [])
             if r.get("exchange") == "lighter" and r.get("symbol") in RH_IDS}
    for s, mid_id in RH_IDS.items():
        ob = get(f"{RH}/api/v1/orderBookOrders?market_id={mid_id}&limit=1")
        bid, ask = float(ob["bids"][0]["price"]), float(ob["asks"][0]["price"])
        out[s] = {"funding_pct_h": rates.get(s, 0.0) * 100 / 8, "mid": (bid + ask) / 2}
    return out


def market_rows(snap: dict, hedge: str = "hl") -> list[dict]:
    """hedge "hl": Hyperliquid (the original table); "rh": Lighter-RH (the shipped hedge venue)."""
    out = []
    for s in TX_IDS:
        t, h = snap["tx"][s], snap["hl"][s]
        txf = float(t["nodeCtx"]["funding"])                  # percent per hour
        if hedge == "rh":
            hf, hmid, name = snap["rh"][s]["funding_pct_h"], snap["rh"][s]["mid"], "Lighter-RH"
        else:
            hf, hmid, name = float(h["funding"]) * 100, float(h["midPx"]), "HL"   # HL: a fraction per hour
        carry = hf - txf                                      # long TxFlow / short hedge earns this (%/h)
        basis = (float(t["nodeCtx"]["midPx"]) / hmid - 1) * 1e4
        out.append({"sym": s, "tx_f": txf, "hl_f": hf, "carry": abs(carry),
                    "dir": f"long TxFlow / short {name}" if carry >= 0 else f"short TxFlow / long {name}",
                    "basis": basis, "tx_vol": float(t["dayNtlVlm"]),
                    "hl_mean": statistics.mean(snap["hl_hist"][s])})
    return out


def model(notional: float, per_week: float, carry_pct_h: float, a: argparse.Namespace, snap: dict) -> dict:
    vol_wk = 2 * notional * per_week                          # TxFlow volume; HL trades the same
    cost_bps = a.tx_maker_bps + a.hl_taker_bps + a.hl_slip_bps + a.legging_bps
    fees_tx = vol_wk * a.tx_maker_bps / 1e4
    trade_cost = vol_wk * cost_bps / 1e4
    carry = notional * carry_pct_h / 100 * 24 * 7
    plat_vol = snap["tx_vol_24h"] * 7
    plat_fees = plat_vol * a.platform_fee_bps / 1e4
    pts = {"volume": POOL * vol_wk / plat_vol, "OI": POOL * notional / snap["tx_oi"],
           "fees": POOL * fees_tx / plat_fees}
    pts["blend"] = sum(pts.values()) / 3
    return {"vol_wk": vol_wk, "trade_cost": trade_cost, "carry": carry, "net": trade_cost - carry,
            "pts": pts}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--notional", type=float, default=3000.0, help="USD per leg (TxFlow = HL)")
    ap.add_argument("--tx-maker-bps", type=float, default=1.5)
    ap.add_argument("--hl-taker-bps", type=float, default=4.5)
    ap.add_argument("--hl-slip-bps", type=float, default=0.5, help="HL half-spread + impact per hedge")
    ap.add_argument("--legging-bps", type=float, default=1.0, help="price drift between TxFlow fill and HL hedge")
    ap.add_argument("--platform-fee-bps", type=float, default=3.0, help="average fee the platform earns per $ volume")
    ap.add_argument("--carry-first", action="store_true",
                    help="the redesign's view: carry vs cost per market, with the shipped dn config")
    a = ap.parse_args(argv)
    if a.carry_first:
        return carry_first(snapshot())
    snap = snapshot()
    rows = market_rows(snap)
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(snap["t"]))
    print(f"### Live inputs ({when})\n")
    print("| Market | TxFlow funding %/h | HL funding %/h | HL 14-day mean %/h | Carry %/h | Direction | "
          "Basis TxFlow vs HL (bps) | TxFlow 24h vol |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['sym']} | {r['tx_f']:+.5f} | {r['hl_f']:+.5f} | {r['hl_mean']:+.5f} | {r['carry']:.5f} | "
              f"{r['dir']} | {r['basis']:+.1f} | ${r['tx_vol'] / 1e6:.1f}M |")
    print(f"\nTxFlow platform: 24h perp volume ${snap['tx_vol_24h'] / 1e6:.0f}M, open interest "
          f"${snap['tx_oi'] / 1e6:.0f}M (sum over every listed perp).\n")
    cost_bps = a.tx_maker_bps + a.hl_taker_bps + a.hl_slip_bps + a.legging_bps
    print(f"### Cost per point, ${a.notional:,.0f} per leg\n")
    print(f"Per $ of TxFlow volume: TxFlow maker {a.tx_maker_bps} + HL taker {a.hl_taker_bps} + HL slippage "
          f"{a.hl_slip_bps} + legging {a.legging_bps} = **{cost_bps:.1f} bps**. Carry: 0 (no edge) and the best "
          "live market's carry.\n")
    best = max(r["carry"] for r in rows)
    print("| Turnover | Round trips / week | TxFlow volume / week | Trading cost / week | Points / week "
          "(volume / OI / fees / blend) | $ per point, carry 0 | $ per point, best live carry |")
    print("|---|---|---|---|---|---|---|")
    for name, (per_week, _) in TURNOVER.items():
        m0 = model(a.notional, per_week, 0.0, a, snap)
        m1 = model(a.notional, per_week, best, a, snap)
        p = m0["pts"]
        cpp0 = m0["net"] / p["blend"] if p["blend"] else float("nan")
        cpp1 = m1["net"] / p["blend"] if p["blend"] else float("nan")
        print(f"| {name} | {per_week:g} | ${m0['vol_wk']:,.0f} | ${m0['trade_cost']:.2f} | "
              f"{p['volume']:.0f} / {p['OI']:.0f} / {p['fees']:.0f} / **{p['blend']:.0f}** | "
              f"**${cpp0:.2f}** | ${cpp1:.2f} (carry ${m1['carry']:.2f}/wk) |")
    return 0


def carry_first(snap: dict) -> int:
    """Per market: what the carry earns per day vs what a maker round trip costs per day when amortised over the
    planner's horizon, at the notional the planner would give one market. Uses the shipped config (dn_config)."""
    from lbot.strategies.dn_config import default_config
    from lbot.strategies.delta_neutral import one_way_cost_bps
    from lbot.strategies.dn_config import hedge_venue, pair_notional
    cfg = default_config()
    d = cfg["dn"]
    one_way = one_way_cost_bps(cfg)
    horizon = float(d["carry"]["horizon_h"])
    total = pair_notional(cfg)
    per_mkt = total * d["alloc"]["max_weight"]
    need = 2 * one_way / 100 / horizon                     # %/h a market must carry to pay its round trip
    rows = market_rows(snap, "rh" if hedge_venue(cfg) == "lighter" else "hl")
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(snap["t"]))
    print(f"### Carry first ({when}), TxFlow vs {d['hedge_env']}: ${per_mkt:,.0f} per market (max weight of "
          f"${total:,.0f} = {d['leverage']} x ${cfg['capital_usd']:.0f}), one way {one_way:.2f} bps "
          f"(maker-first hedge, {d['costs_bps']['hedge_taker_share']:.0%} escalated), horizon {horizon:.0f} h\n")
    print(f"A market qualifies when its carry is >= {need:.5f} %/h.\n")
    print("| Market | Carry %/h (live) | Carry $/day | Round trip $ | Cost $/day over the horizon | Net $/day "
          "before points | Break-even hold | Qualifies |")
    print("|---|---|---|---|---|---|---|---|")
    any_pos = False
    for r in rows:
        c = r["carry"]
        carry_day = per_mkt * c / 100 * 24
        rt = per_mkt * 2 * one_way / 1e4
        cost_day = rt / (horizon / 24)
        net = carry_day - cost_day
        be = rt / (per_mkt * c / 100) if c > 0 else float("inf")
        ok = c >= need
        any_pos = any_pos or ok
        print(f"| {r['sym']} | {c:.5f} ({r['dir'].split(' / ')[0]}) | ${carry_day:.2f} | ${rt:.2f} | ${cost_day:.2f} | "
              f"**${net:+.2f}** | {'never' if be == float('inf') else f'{be:.0f} h'} | {'yes' if ok else 'no'} |")
    print(f"\nNet-positive before points right now: {'YES' if any_pos else 'NO'} (live funding snapshot; TxFlow "
          f"publishes no funding history, so persistence is unknown until the paper runs record it)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
