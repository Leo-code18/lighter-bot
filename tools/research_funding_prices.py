"""1-minute reference prices for the liquidation simulation (public klines, no key).

    python tools/research_funding_prices.py --coins BTC,ETH,SOL --days 180
    python tools/research_funding_prices.py --coins-file research/data/prices/coins.json

Source order per coin: Binance USDT perp (fapi klines), else Hyperliquid candleSnapshot 1m (5000 per request).
Cache: research/data/prices/<COIN>_1m.npz with t0_ms and float32 arrays close/high/low, one element per minute from t0_ms,
forward-filled over gaps. The perp-DEX prices track these within a few bps, which is the right order for margin checks.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_common import DAY_MS, PRICES, Limiter, http, load_symmap  # noqa: E402
from research_funding_lib import window  # noqa: E402

MIN = 60_000
BLIM = Limiter(0.28)
ALIM = Limiter(0.28)  # Aster has its own budget: use both hosts in parallel
HLIM = Limiter(2.5)


def binance(sym: str, t0: int, t1: int, host: str = "https://fapi.binance.com", interval: str = "1m"):
    """Klines from a Binance-style API. interval '5m' bars are expanded to minutes (close held, bar high/low applied to every
    minute = conservative for liquidation checks); used for the long tail to save requests."""
    bar = {"1m": 1, "5m": 5}[interval]
    out = []
    a = t0
    lim = BLIM if "binance" in host else ALIM
    while a < t1:
        r = http("GET", host + "/fapi/v1/klines", lim,
                 params=dict(symbol=sym, interval=interval, limit=1500, startTime=a, endTime=min(t1, a + 1500 * bar * MIN - 1)))
        if not r:
            a += 1500 * bar * MIN
            continue
        for k in r:
            for m in range(bar):
                out.append((int(k[0]) + m * MIN, float(k[4]), float(k[2]), float(k[3])))
        a = int(r[-1][0]) + bar * MIN
    return out


def hl(coin: str, t0: int, t1: int):
    """Hyperliquid only serves the most recent 5000 candles per interval, so 1m would cover just 3.5 days: use 1h bars
    (5000 h = 208 days) and expand them to minutes (hourly close held, hourly high/low applied to every minute = conservative)."""
    out = []
    a = t0
    while a < t1:
        r = http("POST", "https://api.hyperliquid.xyz/info", HLIM,
                 json={"type": "candleSnapshot", "req": {"coin": coin, "interval": "1h", "startTime": a, "endTime": min(t1, a + 4000 * 3_600_000 - 1)}})
        if not r:
            a += 4000 * 3_600_000
            continue
        for k in r:
            t = int(k["t"])
            for m in range(60):
                out.append((t + m * MIN, float(k["c"]), float(k["h"]), float(k["l"])))
        a = int(r[-1]["t"]) + 3_600_000
    return out


def fetch_coin(coin: str, t0: int, t1: int, bsym: str | None, hsym: str | None, asym: str | None = None, prefer_aster: bool = False, interval: str = "1m") -> str:
    path = PRICES / f"{coin}_1m.npz"
    if path.exists():
        return "cached"
    rows, src = [], ""
    if bsym and asym and prefer_aster:
        bsym, asym = None, asym
    if bsym:
        try:
            rows, src = binance(bsym, t0, t1, interval=interval), "binance" + ("" if interval == "1m" else interval)
        except Exception as e:  # noqa: BLE001
            print("binance fail", coin, repr(e)[:80], flush=True)
    if len(rows) < 0.8 * (t1 - t0) / MIN and asym:
        try:
            rows, src = binance(asym, t0, t1, "https://fapi.asterdex.com", interval), "aster" + ("" if interval == "1m" else interval)
        except Exception as e:  # noqa: BLE001
            print("aster fail", coin, repr(e)[:80], flush=True)
    if len(rows) < 0.8 * (t1 - t0) / MIN and hsym:
        try:
            rows, src = hl(hsym, t0, t1), "hl1h"
        except Exception as e:  # noqa: BLE001
            print("hl fail", coin, repr(e)[:80], flush=True)
    if not rows:
        return "none"
    n = (t1 - t0) // MIN + 1
    cl = np.full(n, np.nan, dtype=np.float32)
    hi = np.full(n, np.nan, dtype=np.float32)
    lo = np.full(n, np.nan, dtype=np.float32)
    for t, c, h, l in rows:
        i = (t - t0) // MIN
        if 0 <= i < n:
            cl[i], hi[i], lo[i] = c, h, l
    # forward fill, then back-fill the head
    for arr in (cl, hi, lo):
        ok = np.isfinite(arr)
        if not ok.any():
            return "none"
        idx = np.where(ok, np.arange(n), 0)
        np.maximum.accumulate(idx, out=idx)
        arr[:] = arr[idx]
        first = np.flatnonzero(ok)[0]
        arr[:first] = arr[first]
    np.savez_compressed(path, t0_ms=np.int64(t0), close=cl, high=hi, low=lo, src=src)
    return f"{src} {len(rows)} rows"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coins", default="")
    ap.add_argument("--coins-file", default="")
    ap.add_argument("--days", type=int, default=180)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--interval", default="1m", choices=["1m", "5m"], help="5m = expanded 5-minute bars (long tail)")
    ap.add_argument("--hl-fallback", action="store_true", help="use Hyperliquid candles for coins with no Binance/Aster symbol")
    a = ap.parse_args()
    coins = a.coins.split(",") if a.coins else json.load(open(a.coins_file))
    t0, t1 = window(a.days)
    t1 += 60 * MIN
    bmap, hmap, amap = load_symmap("binance"), load_symmap("hl"), load_symmap("aster")
    print(f"{len(coins)} coins, window {t0}..{t1}", flush=True)

    def job(c):
        t = time.time()
        r = fetch_coin(c, t0, t1, bmap.get(c), hmap.get(c) if a.hl_fallback else None, amap.get(c), prefer_aster=(coins.index(c) % 2 == 1), interval=a.interval)
        print(f"{c}: {r} ({time.time() - t:.0f}s)", flush=True)

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        list(ex.map(job, coins))


def load_prices(coin: str):
    p = PRICES / f"{coin}_1m.npz"
    if not p.exists():
        return None
    z = np.load(p, allow_pickle=False)
    return int(z["t0_ms"]), z["close"], z["high"], z["low"]


if __name__ == "__main__":
    main()
