"""Public order-book depth snapshots -> taker slippage at $0.5k..$5k notional, per venue and coin.

    python tools/research_funding_books.py --coins BTC,ETH,SOL --venues hl,lighter,dydx --passes 3 --gap 45
    python tools/research_funding_books.py --coins-file research/data/books/coins.json --passes 3

Slippage is measured from the mid and includes half the spread (buy side and sell side averaged), in bps.
Output: research/data/books/books_<utc>.json (raw per-pass numbers) and research/data/books/slippage.csv (median over passes).
A single time-of-day sample: treat the numbers as indicative (+-2x), and see the report's assumptions.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from research_funding_common import BOOKS, Limiter, http, load_symmap  # noqa: E402

SIZES = [500, 1000, 2000, 3000, 5000]
LIM = {"hl": Limiter(1.05), "lighter": Limiter(1.1), "dydx": Limiter(0.12), "aster": Limiter(0.1), "backpack": Limiter(0.1),
       "extended": Limiter(0.1), "grvt": Limiter(0.1), "pacifica": Limiter(0.15), "aevo": Limiter(0.15),
       "paradex": Limiter(0.1), "binance": Limiter(0.1)}
LIGHTER_IDS: dict[str, int] = {}


def book(venue: str, sym: str):
    """-> (bids, asks) each [(px, base_size)] best first."""
    L = LIM[venue]
    if venue == "hl":
        r = http("POST", "https://api.hyperliquid.xyz/info", L, json={"type": "l2Book", "coin": sym})["levels"]
        return [(float(x["px"]), float(x["sz"])) for x in r[0]], [(float(x["px"]), float(x["sz"])) for x in r[1]]
    if venue == "lighter":
        if not LIGHTER_IDS:
            for x in http("GET", "https://mainnet.zklighter.elliot.ai/api/v1/orderBooks", L)["order_books"]:
                if x["market_type"] == "perp":
                    LIGHTER_IDS[x["symbol"]] = x["market_id"]
        r = http("GET", "https://mainnet.zklighter.elliot.ai/api/v1/orderBookOrders", L,
                 params=dict(market_id=LIGHTER_IDS[sym], limit=250))
        def agg(side):
            d = {}
            for o in side:
                d[float(o["price"])] = d.get(float(o["price"]), 0.0) + float(o["remaining_base_amount"])
            return d
        b, a = agg(r.get("bids", [])), agg(r.get("asks", []))
        return sorted(b.items(), reverse=True), sorted(a.items())
    if venue == "dydx":
        r = http("GET", f"https://indexer.dydx.trade/v4/orderbooks/perpetualMarket/{sym}", L)
        return [(float(x["price"]), float(x["size"])) for x in r["bids"]], [(float(x["price"]), float(x["size"])) for x in r["asks"]]
    if venue in ("aster", "binance"):
        host = "https://fapi.asterdex.com" if venue == "aster" else "https://fapi.binance.com"
        r = http("GET", host + "/fapi/v1/depth", L, params=dict(symbol=sym, limit=100 if venue == "aster" else 100))
        return [(float(p), float(q)) for p, q in r["bids"]], [(float(p), float(q)) for p, q in r["asks"]]
    if venue == "backpack":
        r = http("GET", "https://api.backpack.exchange/api/v1/depth", L, params=dict(symbol=sym))
        return (sorted(((float(p), float(q)) for p, q in r["bids"]), reverse=True),
                sorted((float(p), float(q)) for p, q in r["asks"]))
    if venue == "extended":
        r = http("GET", f"https://api.starknet.extended.exchange/api/v1/info/markets/{sym}/orderbook", L)["data"]
        return [(float(x["price"]), float(x["qty"])) for x in r["bid"]], [(float(x["price"]), float(x["qty"])) for x in r["ask"]]
    if venue == "grvt":
        r = http("POST", "https://market-data.grvt.io/full/v1/book", L, json=dict(instrument=sym, depth=50))["result"]
        return [(float(x["price"]), float(x["size"])) for x in r["bids"]], [(float(x["price"]), float(x["size"])) for x in r["asks"]]
    if venue == "pacifica":
        r = http("GET", "https://api.pacifica.fi/api/v1/book", L, params=dict(symbol=sym))["data"]["l"]
        return [(float(x["p"]), float(x["a"])) for x in r[0]], [(float(x["p"]), float(x["a"])) for x in r[1]]
    if venue == "aevo":
        r = http("GET", "https://api.aevo.xyz/orderbook", L, params=dict(instrument_name=sym))
        return [(float(p), float(q)) for p, q, *_ in r["bids"]], [(float(p), float(q)) for p, q, *_ in r["asks"]]
    if venue == "paradex":
        r = http("GET", f"https://api.prod.paradex.trade/v1/orderbook/{sym}", L, params=dict(depth=50))
        return (sorted(((float(p), float(q)) for p, q in r["bids"]), reverse=True),
                sorted((float(p), float(q)) for p, q in r["asks"]))
    raise KeyError(venue)


def walk(levels, notional: float) -> float | None:
    """Average fill price buying/selling `notional` USD through levels; None if the book is too thin."""
    need, cost, qty = notional, 0.0, 0.0
    for px, sz in levels:
        v = px * sz
        take = min(v, need)
        cost += take
        qty += take / px
        need -= take
        if need <= 1e-9:
            return cost / qty
    return None


def metrics(bids, asks) -> dict | None:
    if not bids or not asks:
        return None
    bb, ba = bids[0][0], asks[0][0]
    if ba <= bb:  # crossed / stale snapshot
        return None
    mid = (bb + ba) / 2
    out = {"mid": mid, "spread_bps": (ba - bb) / mid * 1e4}
    for n in SIZES:
        b, a = walk(asks, n), walk(bids, n)
        out[f"slip_{n}"] = None if (a is None or b is None) else ((b - mid) / mid + (mid - a) / mid) / 2 * 1e4
    out["depth10_usd"] = min(sum(p * s for p, s in bids if p >= mid * 0.999), sum(p * s for p, s in asks if p <= mid * 1.001))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coins", default="")
    ap.add_argument("--coins-file", default="")
    ap.add_argument("--venues", default="hl,lighter,dydx,aster,backpack,extended,grvt,pacifica,aevo,paradex")
    ap.add_argument("--passes", type=int, default=3)
    ap.add_argument("--gap", type=float, default=45.0)
    ap.add_argument("--out", default="slippage.csv", help="csv name under research/data/books (use another name for repeat snapshots)")
    a = ap.parse_args()
    coins = a.coins.split(",") if a.coins else json.load(open(a.coins_file))
    venues = a.venues.split(",")
    smap = {v: load_symmap(v) for v in venues}
    jobs = [(v, c, smap[v][c]) for v in venues for c in coins if c in smap[v]]
    print(f"{len(jobs)} book jobs x {a.passes} passes", flush=True)
    res: dict[str, dict[str, list]] = {}

    def do(j):
        v, c, s = j
        try:
            m = metrics(*book(v, s))
        except Exception as e:  # noqa: BLE001
            print("FAIL", v, c, repr(e)[:100], flush=True)
            return
        if m:
            res.setdefault(v, {}).setdefault(c, []).append(m)

    for p in range(a.passes):
        t = time.time()
        with ThreadPoolExecutor(max_workers=len(venues)) as ex:  # parallel across venues, serialised by per-venue limiter
            by_v = {v: [j for j in jobs if j[0] == v] for v in venues}
            futs = [ex.submit(lambda v=v: [do(j) for j in by_v[v]]) for v in venues]
            [f.result() for f in futs]
        print(f"pass {p + 1}/{a.passes} done in {time.time() - t:.0f}s", flush=True)
        if p < a.passes - 1:
            time.sleep(max(0, a.gap - (time.time() - t)))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    json.dump(res, open(BOOKS / f"books_{stamp}.json", "w"))
    path = BOOKS / a.out
    exists = path.exists()
    with path.open("a", newline="") as f:
        w = csv.writer(f)
        if not exists:
            w.writerow(["utc", "venue", "coin", "n_pass", "mid", "spread_bps"] + [f"slip_{n}" for n in SIZES] + ["depth10_usd"])
        for v, d in res.items():
            for c, ms in d.items():
                def med(k):
                    xs = [m[k] for m in ms if m.get(k) is not None]
                    return f"{statistics.median(xs):.4f}" if xs else ""
                w.writerow([stamp, v, c, len(ms), f"{ms[0]['mid']:.6g}", med("spread_bps")] + [med(f"slip_{n}") for n in SIZES] + [med("depth10_usd")])
    print("saved", BOOKS / f"books_{stamp}.json")


if __name__ == "__main__":
    main()
