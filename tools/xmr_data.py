"""XMR premium backtest: public-data fetchers (research only: no accounts, keys or orders).

    python -B tools/xmr_data.py fetch            # funding (dYdX, Lighter 77, Hyperliquid), candles, in this order
    python -B tools/xmr_data.py funding          # only the three funding series
    python -B tools/xmr_data.py candles          # Binance 1m, dYdX 1h/1m, Hyperliquid 1m/5m/15m/1h
    python -B tools/xmr_data.py books [n] [gap]  # dYdX XMR order-book samples (default 6 x 600 s)

Outputs
  backtest-data/xmr-premium-2026-10-27/funding_{dydx,lighter,hl}_XMR.csv   hourly funding (tracked)
  data/cache/xmr/*.csv|jsonl                                               candles + book samples (git-ignored)

Conventions: rate_1h = funding per HOUR as a plain fraction, positive = longs pay shorts (all three venues).
Lighter returns `rate` in PERCENT per hour with direction long/short (short = negative); Hyperliquid and dYdX
return fractions per hour. ts_ms = settlement hour (rounded to the hour; the exchanges stamp a few ms late).
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import csv
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "backtest-data" / "xmr-premium-2026-10-27"
CACHE = ROOT / "data" / "cache" / "xmr"
HOUR = 3_600_000
MIN = 60_000

DYDX = "https://indexer.dydx.trade/v4/"
LIGHTER = "https://mainnet.zklighter.elliot.ai/api/v1/"
HL = "https://api.hyperliquid.xyz/info"
BINANCE = "https://fapi.binance.com/fapi/v1/klines"
BINANCE_START_MS = 1757030400000  # 2025-09-05 00:00 UTC (a few days before Lighter market 77's first funding hour, 2025-09-08)

_S = requests.Session()
_S.headers["User-Agent"] = "Mozilla/5.0 (research; public market data)"


def http(method: str, url: str, gap: float = 0.3, retries: int = 7, **kw):
    kw.setdefault("timeout", 30)
    last = None
    for a in range(retries):
        time.sleep(gap)
        try:
            r = _S.request(method, url, **kw)
            if r.status_code in (429, 418, 403, 500, 502, 503, 504, 520, 522):
                last = f"HTTP {r.status_code}"
                time.sleep(min(60, 2 ** a * (3 if r.status_code in (429, 418) else 1)))
                continue
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:  # noqa: PERF203
            last = repr(e)[:160]
            time.sleep(min(30, 2 ** a))
    raise RuntimeError(f"{url} failed: {last}")


def iso_ms(s: str) -> int:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)


def ms_iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def hour_round(ms: int) -> int:
    return int(round(ms / HOUR)) * HOUR


def write_funding(path: Path, rows: dict[int, tuple[float, float | None]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ts_ms", "utc", "rate_1h", "ref_price"])
        for ts in sorted(rows):
            r, p = rows[ts]
            w.writerow([ts, ms_iso(ts)[:19] + "Z", f"{r:.10g}", "" if p is None else f"{p:.6g}"])


# --------------------------------------------------------------------------- funding
def fetch_dydx_funding() -> dict:
    """Page backwards from now to the market's first record."""
    rows: dict[int, tuple[float, float | None]] = {}
    before = None
    lim = 1000
    while True:
        p = {"limit": lim}
        if before:
            p["effectiveBeforeOrAt"] = before
        r = http("GET", DYDX + "historicalFunding/XMR-USD", params=p, gap=0.25)["historicalFunding"]
        if not r:
            break
        if lim == 1000 and len(r) <= 100:  # server caps at 100: stay with it
            lim = 100
        oldest = min(iso_ms(x["effectiveAt"]) for x in r)
        for x in r:
            rows[hour_round(iso_ms(x["effectiveAt"]))] = (float(x["rate"]), float(x["price"]))
        before = ms_iso(oldest - 1)
        if len(r) < lim:
            break
    return rows


def fetch_lighter_funding(market_id: int = 77) -> dict:
    """30-day windows from 2025-01-01 (market 77 started late 2025); rate is percent per hour."""
    rows: dict[int, tuple[float, float | None]] = {}
    s = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp())
    end = int(time.time())
    while s < end:
        e = min(end, s + 30 * 86400)
        r = http("GET", LIGHTER + "fundings", gap=1.1,
                 params=dict(market_id=market_id, resolution="1h", start_timestamp=s, end_timestamp=e, count_back=0))
        for x in r.get("fundings", []):
            v = float(x["rate"]) / 100.0
            rows[hour_round(int(x["timestamp"]) * 1000)] = (-v if x["direction"] == "short" else v, None)
        s = e - 3600 if e < end else e  # windows overlap by one hour: the API drops the boundary hour of a window
    return rows


def fetch_hl_funding(coin: str = "XMR") -> dict:
    rows: dict[int, tuple[float, float | None]] = {}
    cur = 1700000000000
    while True:
        r = http("POST", HL, json={"type": "fundingHistory", "coin": coin, "startTime": cur}, gap=0.3)
        if not r:
            break
        for x in r:
            rows[hour_round(int(x["time"]))] = (float(x["fundingRate"]), None)
        if len(r) < 500:
            break
        cur = r[-1]["time"] + 1
    return rows


def run_funding(only: set | None = None) -> None:
    for name, fn in (("dydx", fetch_dydx_funding), ("lighter", fetch_lighter_funding), ("hl", fetch_hl_funding)):
        if only and name not in only:
            continue
        t = time.time()
        rows = fn()
        write_funding(OUT / f"funding_{name}_XMR.csv", rows)
        ts = sorted(rows)
        print(f"{name}: {len(rows)} rows {ms_iso(ts[0])} .. {ms_iso(ts[-1])} ({time.time() - t:.0f}s)", flush=True)


# --------------------------------------------------------------------------- candles
def run_binance_1m() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / "binance_XMRUSDT_1m.csv"
    a = BINANCE_START_MS
    end = int(time.time() * 1000)
    n = 0
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_ms", "open", "high", "low", "close", "volume"])
        while a < end:
            r = http("GET", BINANCE, gap=0.35, params=dict(symbol="XMRUSDT", interval="1m", limit=1500, startTime=a))
            if not r:
                a += 1500 * MIN
                continue
            for k in r:
                w.writerow([k[0], k[1], k[2], k[3], k[4], k[5]])
            n += len(r)
            a = int(r[-1][0]) + MIN
            if len(r) < 2:
                break
    print(f"binance 1m: {n} rows -> {p.name}", flush=True)


def run_dydx_candles(resolution: str, back_ms: int | None) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / f"dydx_XMR-USD_{resolution}.csv"
    rows = {}
    to = None
    stop = None if back_ms is None else int(time.time() * 1000) - back_ms
    while True:
        prm = {"resolution": resolution, "limit": 100}
        if to:
            prm["toISO"] = to
        r = http("GET", DYDX + "candles/perpetualMarkets/XMR-USD", gap=0.25, params=prm)["candles"]
        if not r:
            break
        oldest = min(iso_ms(c["startedAt"]) for c in r)
        for c in r:
            rows[iso_ms(c["startedAt"])] = c
        if stop is not None and oldest <= stop:
            break
        to = ms_iso(oldest - 1)
        if len(r) < 100:
            break
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_ms", "open", "high", "low", "close", "usd_volume", "trades", "mid_open", "mid_close"])
        for t in sorted(rows):
            c = rows[t]
            w.writerow([t, c["open"], c["high"], c["low"], c["close"], c["usdVolume"], c["trades"],
                        c.get("orderbookMidPriceOpen", ""), c.get("orderbookMidPriceClose", "")])
    ts = sorted(rows)
    print(f"dydx {resolution}: {len(rows)} rows {ms_iso(ts[0])} .. {ms_iso(ts[-1])}", flush=True)


def run_hl_candles() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    now = int(time.time() * 1000)
    for iv in ("1m", "5m", "15m", "1h"):
        r = http("POST", HL, gap=0.5,
                 json={"type": "candleSnapshot", "req": {"coin": "XMR", "interval": iv, "startTime": 1700000000000, "endTime": now}})
        p = CACHE / f"hl_XMR_{iv}.csv"
        with p.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["t_ms", "open", "high", "low", "close", "volume"])
            for k in r:
                w.writerow([k["t"], k["o"], k["h"], k["l"], k["c"], k["v"]])
        print(f"hl {iv}: {len(r)} rows {ms_iso(r[0]['t'])} .. {ms_iso(r[-1]['t'])}", flush=True)


# --------------------------------------------------------------------------- order-book samples
def run_books(n: int = 6, gap_s: int = 600) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / "dydx_books_XMR.jsonl"
    for i in range(n):
        t = int(time.time() * 1000)
        ob = http("GET", DYDX + "orderbooks/perpetualMarket/XMR-USD", gap=0.2)
        mk = http("GET", DYDX + "perpetualMarkets", gap=0.2, params={"ticker": "XMR-USD"})["markets"]["XMR-USD"]
        rec = {"t_ms": t, "utc": ms_iso(t), "oracle": mk["oraclePrice"], "imf": mk["initialMarginFraction"],
               "mmf": mk["maintenanceMarginFraction"], "next_funding": mk.get("nextFundingRate"),
               "bids": ob["bids"], "asks": ob["asks"]}
        with p.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        print(f"sample {i + 1}/{n} {rec['utc']} oracle {rec['oracle']} bids {len(ob['bids'])} asks {len(ob['asks'])}", flush=True)
        if i < n - 1:
            time.sleep(gap_s)


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "fetch"
    if cmd in ("fetch", "funding"):
        run_funding(set(sys.argv[2].split(",")) if len(sys.argv) > 2 else None)
    if cmd in ("fetch", "candles"):
        run_binance_1m()
        run_dydx_candles("1HOUR", None)
        run_dydx_candles("1MIN", 4 * 86400 * 1000)
        run_hl_candles()
    if cmd == "books":
        run_books(int(sys.argv[2]) if len(sys.argv) > 2 else 6, int(sys.argv[3]) if len(sys.argv) > 3 else 600)


if __name__ == "__main__":
    main()
