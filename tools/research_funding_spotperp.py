"""Same-venue spot + perp cash-and-carry (long spot, short perp): which venues list both, spot depth, and net carry.

    python tools/research_funding_spotperp.py books      # public spot order books -> research/data/books/slippage_spot.csv
    python tools/research_funding_spotperp.py analyze --days 180

Capital model: spot notional S plus perp margin.
  * 'separate' margin (spot is NOT perp collateral): capital = S x (1 + 1/L), L = 3.
  * 'unified' (spot counts as collateral at LTV q >= 1/L): capital = S x 1.10 (10% buffer).
Costs: spot taker fee + perp taker fee + measured depth slippage on both legs, entry and exit (taker/taker).
Funding: the short perp RECEIVES positive funding and PAYS negative funding; spot earns nothing (no staking yield assumed).
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_analyze import simulate_pair, trailing_mean  # noqa: E402
from research_funding_common import BOOKS, DATA, FUND, Limiter, http, load_symmap, norm  # noqa: E402
from research_funding_books import metrics  # noqa: E402
from research_funding_lib import FEES, load_grid  # noqa: E402

RES = DATA / "results"
RES.mkdir(parents=True, exist_ok=True)

# spot taker/maker bps (tags: C = venue docs, R = reported, A = assumed)
SPOT_FEES = {
    "hl": (7.0, 4.0),        # C hyperliquid fees page, spot tier 0
    "lighter": (0.0, 0.0),   # C docs.lighter.xyz trading-fees (Standard)
    "extended": (2.5, 0.0),  # C docs.extended.exchange flat fee for perps and spot
    "paradex": (0.0, 0.0),   # C retail orders (UI / interactive-JWT API)
    "aster": (4.0, 0.5),     # C docs.asterdex.com spot-fee-structure
    "pacifica": (4.0, 1.5),  # C docs.pacifica.fi spot fees follow the perp schedule
    "backpack": (10.0, 8.0), # C support.backpack.exchange trading-fees, Tier 1 spot 0.10% taker / 0.08% maker (USDT/USDC pair 0%)
    "binance": (10.0, 10.0), # R base spot
    "okx": (10.0, 8.0),      # R base spot
}
# does spot count as perp collateral (unified margin)? value = LTV, None = no (perp needs USDC margin)
UNIFIED_LTV = {
    "lighter": {"ETH": 0.80},            # C docs.lighter.xyz multi-asset-margin (UTA; ETH, weETH, XAUT)
    "extended": {"BTC": 0.90, "ETH": 0.90},  # C docs.extended.exchange unified-margin-and-balances (wBTC/ETH 90%)
    "pacifica": {"SOL": 0.80},           # C docs.pacifica.fi spot-collateral + /api/v1/spot_assets (SOL only, 10k cap)
    "backpack": "haircut",               # C /api/v1/collateral exposes per-asset haircut functions (borrow-lend)
    "hl": {},                            # C unified account: spot USDC only; HYPE/BTC collateral needs portfolio margin (>$10k)
    "paradex": {},                       # C non-USDC balances do not count toward free collateral
    "aster": {},                         # A not verified
}


def spot_markets() -> dict[str, dict[str, str]]:
    """venue -> {coin: spot symbol}."""
    out: dict[str, dict[str, str]] = {}
    sp = json.load(open(FUND / "hl_spot.json"))
    ml = json.load(open(FUND / "maxlev.json"))
    hl = {}
    for p in sp:
        if p["quote"] != "USDC":
            continue
        b = p["base"]
        for cand in (b, b[1:] if b.startswith("U") else b, norm(b)):
            if cand in ml:
                hl.setdefault(cand, p["name"])
                break
    out["hl"] = hl
    L = Limiter(1.1)
    books = http("GET", "https://mainnet.zklighter.elliot.ai/api/v1/orderBooks", L)["order_books"]
    out["lighter"] = {norm(b["symbol"].split("/")[0]): str(b["market_id"]) for b in books if b["market_type"] == "spot"}
    bp = http("GET", "https://api.backpack.exchange/api/v1/markets", None)
    out["backpack"] = {norm(m["baseSymbol"]): m["symbol"] for m in bp if m.get("marketType") == "SPOT" and m.get("quoteSymbol") == "USDC"}
    out["extended"] = {"BTC": "BTCSPOT-USD", "ETH": "ETHSPOT-USD"}
    out["paradex"] = {"ETH": "ETH-USD"}
    a = http("GET", "https://sapi.asterdex.com/api/v1/exchangeInfo", None)["symbols"]
    out["aster"] = {norm(s["baseAsset"]): s["symbol"] for s in a if s.get("quoteAsset") == "USDT" and s.get("status", "TRADING") == "TRADING"
                    and not s["baseAsset"].startswith("TEST")}
    out["binance"] = {c: f"{c}USDT" for c in ("BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "LINK", "AVAX", "SUI", "ENA", "HYPE")}
    out["okx"] = {c: f"{c}-USDT" for c in ("BTC", "ETH", "SOL", "XRP", "DOGE", "LINK", "AVAX", "SUI")}
    return out


def spot_book(venue: str, sym: str):
    L = Limiter(0.25)
    if venue == "hl":
        r = http("POST", "https://api.hyperliquid.xyz/info", Limiter(0.6), json={"type": "l2Book", "coin": sym})["levels"]
        return [(float(x["px"]), float(x["sz"])) for x in r[0]], [(float(x["px"]), float(x["sz"])) for x in r[1]]
    if venue == "lighter":
        r = http("GET", "https://mainnet.zklighter.elliot.ai/api/v1/orderBookOrders", Limiter(1.2), params=dict(market_id=int(sym), limit=250))
        def agg(side):
            d = {}
            for o in side:
                d[float(o["price"])] = d.get(float(o["price"]), 0.0) + float(o["remaining_base_amount"])
            return d
        return sorted(agg(r.get("bids", [])).items(), reverse=True), sorted(agg(r.get("asks", [])).items())
    if venue == "backpack":
        r = http("GET", "https://api.backpack.exchange/api/v1/depth", L, params=dict(symbol=sym))
        return sorted(((float(p), float(q)) for p, q in r["bids"]), reverse=True), sorted((float(p), float(q)) for p, q in r["asks"])
    if venue == "extended":
        r = http("GET", f"https://api.starknet.extended.exchange/api/v1/info/markets/{sym}/orderbook", L)["data"]
        return [(float(x["price"]), float(x["qty"])) for x in r["bid"]], [(float(x["price"]), float(x["qty"])) for x in r["ask"]]
    if venue == "paradex":
        r = http("GET", f"https://api.prod.paradex.trade/v1/orderbook/{sym}", L, params=dict(depth=50))
        return sorted(((float(p), float(q)) for p, q in r["bids"]), reverse=True), sorted((float(p), float(q)) for p, q in r["asks"])
    if venue == "aster":
        r = http("GET", "https://sapi.asterdex.com/api/v1/depth", L, params=dict(symbol=sym, limit=100))
        return [(float(p), float(q)) for p, q in r["bids"]], [(float(p), float(q)) for p, q in r["asks"]]
    if venue == "binance":
        r = http("GET", "https://api.binance.com/api/v3/depth", L, params=dict(symbol=sym, limit=100))
        return [(float(p), float(q)) for p, q in r["bids"]], [(float(p), float(q)) for p, q in r["asks"]]
    if venue == "okx":
        r = http("GET", "https://www.okx.com/api/v5/market/books", L, params=dict(instId=sym, sz=100))["data"][0]
        return [(float(x[0]), float(x[1])) for x in r["bids"]], [(float(x[0]), float(x[1])) for x in r["asks"]]
    raise KeyError(venue)


def cmd_books(a) -> None:
    mk = spot_markets()
    json.dump(mk, open(BOOKS / "spot_markets.json", "w"), indent=0)
    perp_ok = {v: set(load_symmap(v)) for v in mk}
    path = BOOKS / "slippage_spot.csv"
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["utc", "venue", "coin", "spot_sym", "mid", "spread_bps", "slip_500", "slip_1000", "slip_2000", "slip_3000", "slip_5000", "depth10_usd"])
        for v, d in mk.items():
            for c, s in d.items():
                if perp_ok.get(v) and c not in perp_ok[v] and v not in ("binance", "okx"):
                    continue  # only coins that also have a perp with funding data on the same venue
                ms = []
                for _ in range(2):
                    try:
                        m = metrics(*spot_book(v, s))
                    except Exception as e:  # noqa: BLE001
                        print("FAIL", v, c, repr(e)[:80], flush=True)
                        break
                    if m:
                        ms.append(m)
                    time.sleep(2)
                if not ms:
                    continue
                def med(k):
                    xs = [m[k] for m in ms if m.get(k) is not None]
                    return f"{statistics.median(xs):.4f}" if xs else ""
                w.writerow([time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), v, c, s, f"{ms[0]['mid']:.6g}", med("spread_bps"),
                            med("slip_500"), med("slip_1000"), med("slip_2000"), med("slip_3000"), med("slip_5000"), med("depth10_usd")])
                f.flush()
                print(v, c, s, "spread", med("spread_bps"), "slip2k", med("slip_2000"), flush=True)


def load_spot_slip() -> dict:
    p = BOOKS / "slippage_spot.csv"
    out = {}
    if p.exists():
        with p.open(newline="") as f:
            for r in csv.DictReader(f):
                out[(r["venue"], r["coin"])] = {k: (float(v) if v not in ("", None) else None) for k, v in r.items() if k.startswith("slip_") or k in ("spread_bps", "depth10_usd")}
    return out


def cmd_analyze(a) -> None:
    mk = json.load(open(BOOKS / "spot_markets.json"))
    perp_slip = {}
    p = BOOKS / "slippage.csv"
    if p.exists():
        with p.open(newline="") as f:
            for r in csv.DictReader(f):
                perp_slip[(r["venue"], r["coin"])] = {k: (float(v) if v not in ("", None) else None) for k, v in r.items() if k.startswith("slip_")}
    sslip = load_spot_slip()
    venues = [v for v in mk if v in FEES]
    H, acc, pay, _ = load_grid(venues, a.days)
    N = len(H)
    rows = []
    for v in venues:
        for c, s in mk[v].items():
            if (v, c) not in acc:
                continue
            f_acc, f_pay = acc[(v, c)], pay[(v, c)]
            n = int(np.isfinite(f_acc).sum())
            if n < 24 * 21:
                continue
            ss = sslip.get((v, c), {})
            ps = perp_slip.get((v, c), {})
            sp2 = ss.get("slip_2000")
            pp2 = ps.get("slip_2000")
            if sp2 is None:  # no spot book measured / too thin at $2k
                continue
            pp2 = 2.0 if pp2 is None else pp2
            tf_s = SPOT_FEES[v][0]
            tf_p = FEES[v][0]
            cost_bps = 2 * (tf_s + tf_p + sp2 + pp2)
            cost = cost_bps / 1e4
            zero = np.where(np.isfinite(f_acc), 0.0, np.nan)
            zpay = np.where(np.isfinite(f_pay), 0.0, np.nan)
            m24 = trailing_mean(f_acc, 24, 18)
            valid = np.isfinite(f_acc)
            # always-on carry over the whole window (one entry, one exit)
            total_f = float(np.nansum(f_pay))
            hrs = int(valid.sum())
            always_net = total_f - cost
            always_apr = (always_net / (hrs / 8760)) * 100
            # dynamic: only long-spot/short-perp (positive funding) trades
            tr = [t for t in simulate_pair(f_acc, zero, f_pay, zpay, cost, 1.0, 0.25, 336, 6, 72) if t[2] == 1]
            net_dyn = sum(t[4] for t in tr)
            held = sum(t[1] - t[0] for t in tr)
            ltv = UNIFIED_LTV.get(v, {})
            unified = (ltv == "haircut") or (isinstance(ltv, dict) and c in ltv)
            kappa = 1.10 if unified else 1 + 1 / 3.0
            rows.append(dict(
                venue=v, coin=c, spot_sym=s, days=round(hrs / 24, 0),
                mean_funding_apr=round(float(np.nanmean(f_acc)) * 8760 * 100, 2),
                last30_funding_apr=round(float(np.nanmean(f_acc[-24 * 30:])) * 8760 * 100, 2),
                pct_hours_pos=round(100 * float(np.nanmean(f_acc > 0)), 1),
                spot_fee_bps=tf_s, perp_fee_bps=tf_p, spot_slip2k=round(sp2, 2), perp_slip2k=round(pp2, 2),
                rt_cost_bps=round(cost_bps, 1), unified=unified, capital_factor=round(kappa, 2),
                always_net_pct_180d=round(100 * always_net, 2), always_net_apr_on_notional=round(always_apr, 2),
                always_net_apr_on_capital=round(always_apr / kappa, 2),
                dyn_trades=len(tr), dyn_net_pct=round(100 * net_dyn, 2), dyn_time_in_mkt=round(100 * held / max(1, hrs), 1),
                dyn_net_apr_on_capital=round(100 * net_dyn / (hrs / 8760) / kappa, 2),
                usd_per_month_on_2k_always=round(always_apr / kappa / 100 * 2000 / 12, 2),
            ))
    rows.sort(key=lambda r: -r["always_net_apr_on_capital"])
    out = RES / "spotperp.csv"
    if rows:
        with out.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    hdr = ["venue", "coin", "days", "mean_funding_apr", "last30_funding_apr", "pct_hours_pos", "rt_cost_bps", "unified", "always_net_apr_on_capital",
           "dyn_trades", "dyn_net_apr_on_capital", "usd_per_month_on_2k_always"]
    print(" | ".join(hdr))
    for r in rows[:60]:
        print(" | ".join(str(r[h]) for h in hdr))
    print(len(rows), "rows ->", out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["books", "analyze"])
    ap.add_argument("--days", type=int, default=180)
    a = ap.parse_args()
    {"books": cmd_books, "analyze": cmd_analyze}[a.mode](a)


if __name__ == "__main__":
    main()
