"""Public-data fetcher for the slow-systematic study (research/setup-systematic.md). No account, no key, read-only GETs/POSTs.

    python tools/research_systematic_data.py binance-1d        # all Binance USDT perps, daily klines from listing (universe + volume)
    python tools/research_systematic_data.py binance-funding   # funding (8h) for the symbols that matter (top-N ever, new listings)
    python tools/research_systematic_data.py binance-1h        # 1h klines for the time-of-day study (BTC ETH SOL + a few)
    python tools/research_systematic_data.py hl                # Hyperliquid: 1d + 4h candles, funding for the core set, listing funding
    python tools/research_systematic_data.py lighter           # Lighter: 1d candles + hourly funding for the core set
    python tools/research_systematic_data.py all

Cache (resumable, gitignored by being under research/data): research/data/candles/{binance,hl,lighter}/<kind>/<SYM>.csv
"""
from __future__ import annotations

import csv
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
D = ROOT / "research" / "data" / "candles"
BN = "https://fapi.binance.com"
HL = "https://api.hyperliquid.xyz/info"
LT = "https://mainnet.zklighter.elliot.ai/api/v1/"
DAY = 86_400_000
NOW = int(time.time() * 1000)

CORE_HL = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "AVAX", "LINK", "ARB", "OP", "SUI", "APT", "NEAR", "AAVE", "LTC", "HYPE", "TON", "ADA"]
CORE_LT = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "AVAX", "LINK", "ARB", "OP", "SUI", "APT", "NEAR", "AAVE", "LTC", "HYPE", "ADA", "TON"]
ONE_H = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "LINKUSDT", "AVAXUSDT"]


def _req(url: str, body: dict | None = None, tries: int = 8):
    for k in range(tries):
        try:
            if body is None:
                rq = urllib.request.Request(url, headers={"User-Agent": "research-systematic/1.0"})
            else:
                rq = urllib.request.Request(url, data=json.dumps(body).encode(),
                                            headers={"Content-Type": "application/json", "User-Agent": "research-systematic/1.0"})
            with urllib.request.urlopen(rq, timeout=40) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (418, 429, 403):
                time.sleep(min(60, 3 * 2 ** k))
                continue
            if e.code == 400:
                return None
            time.sleep(1 + k)
        except Exception:  # noqa: BLE001 - public endpoint, back off and retry
            time.sleep(1 + k)
    return None


def _write(path: Path, header: list[str], rows: list[list]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


# ---------------------------------------------------------------- Binance
def bn_universe() -> list[dict]:
    p = D / "binance" / "universe.json"
    if p.exists() and time.time() - p.stat().st_mtime < 3 * 86400:
        return json.loads(p.read_text())
    info = _req(BN + "/fapi/v1/exchangeInfo")
    out = []
    for s in info["symbols"]:
        if s.get("contractType") != "PERPETUAL" or s.get("quoteAsset") != "USDT":
            continue
        out.append({"symbol": s["symbol"], "base": s["baseAsset"], "status": s["status"], "onboard": s.get("onboardDate"),
                    "underlying": s.get("underlyingType"), "sub": s.get("underlyingSubType")})
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out))
    return out


def bn_klines(sym: str, interval: str, start_ms: int, end_ms: int = NOW) -> list[list]:
    step = {"1d": DAY, "1h": 3_600_000, "4h": 4 * 3_600_000}[interval]
    out, a = [], start_ms
    while a < end_ms:
        rows = _req(f"{BN}/fapi/v1/klines?symbol={sym}&interval={interval}&limit=1500&startTime={a}&endTime={end_ms}")
        if not rows:
            break
        out += rows
        a = rows[-1][0] + step
        if len(rows) < 1500:
            break
        time.sleep(0.15)
    return out


def do_binance_1d():
    uni = bn_universe()
    print("binance perps:", len(uni), flush=True)
    for i, u in enumerate(uni):
        p = D / "binance" / "1d" / f"{u['symbol']}.csv"
        if p.exists() and p.stat().st_mtime > time.time() - 2 * 86400:
            continue
        rows = bn_klines(u["symbol"], "1d", 1568000000000)
        rows = [[r[0], r[1], r[2], r[3], r[4], r[5], r[7], r[8]] for r in rows if r[0] < NOW - 3600_000]
        if rows:
            _write(p, ["t", "o", "h", "l", "c", "vol", "qvol", "trades"], rows)
        if i % 25 == 0:
            print(f"  1d {i}/{len(uni)} {u['symbol']} {len(rows)}", flush=True)
        time.sleep(0.12)


def bn_funding(sym: str, start_ms: int, end_ms: int = NOW, max_pages: int = 20) -> list[list]:
    out, a = [], start_ms
    for _ in range(max_pages):
        rows = _req(f"{BN}/fapi/v1/fundingRate?symbol={sym}&limit=1000&startTime={a}&endTime={end_ms}")
        if not rows:
            break
        out += [[r["fundingTime"], r["fundingRate"], r.get("markPrice", "")] for r in rows]
        if len(rows) < 1000:
            break
        a = rows[-1]["fundingTime"] + 1
        time.sleep(0.7)
    return out


def symbols_of_interest(top_n: int = 40) -> tuple[list[str], list[str]]:
    """(ever in the point-in-time top-N by 30d volume at a month-end, new listings since 2021)."""
    import pandas as pd
    uni = {u["symbol"]: u for u in bn_universe()}
    qv = {}
    for s in uni:
        p = D / "binance" / "1d" / f"{s}.csv"
        if p.exists():
            df = pd.read_csv(p, usecols=["t", "qvol"])
            qv[s] = pd.Series(df["qvol"].values, index=pd.to_datetime(df["t"], unit="ms"))
    panel = pd.DataFrame(qv).sort_index()
    roll = panel.rolling(30, min_periods=20).mean()
    ever = set()
    for d in roll.index[::7]:
        row = roll.loc[d].dropna().sort_values(ascending=False)
        ever |= set(row.index[:top_n])
    newl = [s for s, u in uni.items() if u["onboard"] and u["onboard"] > 1609459200000 and u["underlying"] in (None, "COIN")]
    return sorted(ever), sorted(newl)


def do_binance_funding():
    ever, newl = symbols_of_interest()
    print("funding: ever-top", len(ever), "new listings", len(newl), flush=True)
    uni = {u["symbol"]: u for u in bn_universe()}
    for i, s in enumerate(ever):
        p = D / "binance" / "funding" / f"{s}.csv"
        if p.exists() and p.stat().st_mtime > time.time() - 2 * 86400:
            continue
        rows = bn_funding(s, 1568000000000)
        if rows:
            _write(p, ["t", "rate", "mark"], rows)
        if i % 10 == 0:
            print(f"  fund {i}/{len(ever)} {s} {len(rows)}", flush=True)
    for i, s in enumerate(newl):  # new listings: only the first ~330 days of funding (one page) is needed
        p = D / "binance" / "funding_new" / f"{s}.csv"
        if p.exists() or (D / "binance" / "funding" / f"{s}.csv").exists():
            continue
        rows = bn_funding(s, uni[s]["onboard"] - 3600_000, max_pages=1)
        if rows:
            _write(p, ["t", "rate", "mark"], rows)
        if i % 25 == 0:
            print(f"  fund-new {i}/{len(newl)} {s} {len(rows)}", flush=True)
        time.sleep(0.5)


def do_binance_1h():
    for s in ONE_H:
        p = D / "binance" / "1h" / f"{s}.csv"
        if p.exists() and p.stat().st_mtime > time.time() - 2 * 86400:
            continue
        rows = bn_klines(s, "1h", 1568000000000)
        rows = [[r[0], r[1], r[2], r[3], r[4], r[5], r[7]] for r in rows if r[0] < NOW - 3600_000]
        _write(p, ["t", "o", "h", "l", "c", "vol", "qvol"], rows)
        print(f"  1h {s} {len(rows)}", flush=True)


# ---------------------------------------------------------------- Hyperliquid
def hl_post(body: dict):
    return _req(HL, body)


def hl_candles(coin: str, interval: str, start_ms: int) -> list[list]:
    rows = hl_post({"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": start_ms, "endTime": NOW}}) or []
    return [[r["t"], r["o"], r["h"], r["l"], r["c"], r["v"], r["n"]] for r in rows if r["t"] < NOW - 3600_000]


def hl_funding(coin: str, start_ms: int, end_ms: int = NOW, max_pages: int = 80) -> list[list]:
    out, a = [], start_ms
    for _ in range(max_pages):
        rows = hl_post({"type": "fundingHistory", "coin": coin, "startTime": a, "endTime": end_ms})
        if not rows:
            break
        out += [[r["time"], r["fundingRate"], r["premium"]] for r in rows]
        if len(rows) < 500:
            break
        a = rows[-1]["time"] + 1
        time.sleep(0.9)
    return out


def do_hl():
    meta = hl_post({"type": "meta"})
    names = [u["name"] for u in meta["universe"] if not u.get("isDelisted")]
    (D / "hl").mkdir(parents=True, exist_ok=True)
    (D / "hl" / "universe.json").write_text(json.dumps(meta["universe"]))
    print("HL coins", len(names), flush=True)
    first = {}
    for i, c in enumerate(names):
        p = D / "hl" / "1d" / f"{c.replace('/', '_')}.csv"
        if not (p.exists() and p.stat().st_mtime > time.time() - 2 * 86400):
            rows = hl_candles(c, "1d", 1672531200000)
            if rows:
                _write(p, ["t", "o", "h", "l", "c", "v", "n"], rows)
        if i % 20 == 0:
            print(f"  hl 1d {i}/{len(names)} {c}", flush=True)
        time.sleep(0.9)
    for c in CORE_HL:
        if c not in names:
            continue
        p = D / "hl" / "4h" / f"{c}.csv"
        if not (p.exists() and p.stat().st_mtime > time.time() - 2 * 86400):
            rows = hl_candles(c, "4h", 1672531200000)
            _write(p, ["t", "o", "h", "l", "c", "v", "n"], rows)
            print(f"  hl 4h {c} {len(rows)}", flush=True)
        time.sleep(0.9)
    # core funding, last ~2.1y
    for c in CORE_HL:
        if c not in names:
            continue
        p = D / "hl" / "funding" / f"{c}.csv"
        if p.exists() and p.stat().st_mtime > time.time() - 2 * 86400:
            continue
        rows = hl_funding(c, NOW - 800 * DAY)
        _write(p, ["t", "rate", "premium"], rows)
        print(f"  hl funding {c} {len(rows)}", flush=True)
    # listing funding for every coin: first 20 days of funding from its first real candle
    import pandas as pd
    for c in names:
        p1 = D / "hl" / "1d" / f"{c.replace('/', '_')}.csv"
        pf = D / "hl" / "funding_new" / f"{c.replace('/', '_')}.csv"
        if not p1.exists() or pf.exists() or (D / "hl" / "funding" / f"{c}.csv").exists():
            continue
        df = pd.read_csv(p1)
        df = df[df["n"] > 0]
        if df.empty:
            continue
        t0 = int(df["t"].iloc[0])
        rows = hl_funding(c, t0 - 3600_000, max_pages=1)
        _write(pf, ["t", "rate", "premium"], rows)
        time.sleep(0.9)
    print("hl done", flush=True)


# ---------------------------------------------------------------- Lighter
def lt_get(path: str):
    return _req(LT + path)


def do_lighter():
    ob = lt_get("orderBooks")["order_books"]
    perps = {o["symbol"]: o["market_id"] for o in ob if o["market_type"] == "perp"}
    (D / "lighter").mkdir(parents=True, exist_ok=True)
    (D / "lighter" / "markets.json").write_text(json.dumps([{k: o.get(k) for k in ("symbol", "market_id", "market_type", "status", "created_at", "taker_fee", "maker_fee", "min_quote_amount")} for o in ob]))
    for c in CORE_LT:
        sym = c if c in perps else None
        if not sym:
            print("  lighter: no", c)
            continue
        mid = perps[sym]
        # candles 1d: page backwards 500 at a time
        rows, end = {}, int(time.time())
        for _ in range(6):
            r = lt_get(f"candles?market_id={mid}&resolution=1d&start_timestamp=1600000000&end_timestamp={end}&count_back=500")
            cs = (r or {}).get("c") or []
            if not cs:
                break
            for x in cs:
                rows[x["t"]] = [x["t"], x["o"], x["h"], x["l"], x["c"], x["v"], x["V"]]
            first = min(x["t"] for x in cs) // 1000
            if len(cs) < 500 or first >= end:
                break
            end = first - 1
            time.sleep(0.5)
        _write(D / "lighter" / "1d" / f"{c}.csv", ["t", "o", "h", "l", "c", "v", "qv"], [rows[k] for k in sorted(rows)])
        # funding 1h: page backwards
        frows, end = {}, int(time.time())
        for _ in range(40):
            r = lt_get(f"fundings?market_id={mid}&resolution=1h&start_timestamp=1600000000&end_timestamp={end}&count_back=1000")
            fs = (r or {}).get("fundings") or []
            if not fs:
                break
            for x in fs:
                sign = 1 if x["direction"] == "long" else -1  # long = longs pay
                frows[x["timestamp"]] = [x["timestamp"] * 1000, sign * float(x["rate"]) / 100.0]
            first = min(x["timestamp"] for x in fs)
            if first >= end:
                break
            end = first - 1
            time.sleep(0.5)
        _write(D / "lighter" / "funding" / f"{c}.csv", ["t", "rate"], [frows[k] for k in sorted(frows)])
        print(f"  lighter {c} mid={mid} candles={len(rows)} funding={len(frows)}", flush=True)


def do_lighter_new():
    """Every Lighter perp listed after the launch batch: 1d candles (60 d), 1h candles (first 10 d), hourly funding (first 30 d)."""
    mk = json.loads((D / "lighter" / "markets.json").read_text())
    perps = [m for m in mk if m["market_type"] == "perp" and int(m["created_at"]) > 1738368000000]  # after 1 Feb 2025
    print("lighter new listings", len(perps), flush=True)
    for i, m in enumerate(perps):
        sym, mid, c0 = m["symbol"], m["market_id"], int(m["created_at"]) // 1000
        p1 = D / "lighter" / "new" / f"{sym}.json"
        if p1.exists():
            continue
        d1 = lt_get(f"candles?market_id={mid}&resolution=1d&start_timestamp={c0 - 86400}&end_timestamp={c0 + 61 * 86400}&count_back=500") or {}
        h1 = lt_get(f"candles?market_id={mid}&resolution=1h&start_timestamp={c0 - 3600}&end_timestamp={c0 + 10 * 86400}&count_back=500") or {}
        fu = lt_get(f"fundings?market_id={mid}&resolution=1h&start_timestamp={c0 - 3600}&end_timestamp={c0 + 30 * 86400}&count_back=1000") or {}
        out = {"symbol": sym, "market_id": mid, "created_ms": int(m["created_at"]),
               "d1": [[x["t"], x["o"], x["h"], x["l"], x["c"], x["v"]] for x in d1.get("c", [])],
               "h1": [[x["t"], x["o"], x["h"], x["l"], x["c"], x["v"]] for x in h1.get("c", [])],
               "fund": [[x["timestamp"] * 1000, (1 if x["direction"] == "long" else -1) * float(x["rate"]) / 100.0] for x in fu.get("fundings", [])]}
        p1.parent.mkdir(parents=True, exist_ok=True)
        p1.write_text(json.dumps(out))
        if i % 20 == 0:
            print(f"  lighter-new {i}/{len(perps)} {sym} d1={len(out['d1'])} h1={len(out['h1'])} fund={len(out['fund'])}", flush=True)
        time.sleep(0.4)


def do_lighter_all():
    """Every Lighter crypto perp (also on HL/Binance or hand-listed): full daily candles + hourly funding history, for the venue-native XS test."""
    mk = json.loads((D / "lighter" / "markets.json").read_text())
    hl_names = {u["name"] for u in json.loads((D / "hl" / "universe.json").read_text())}
    bn_bases = {u["base"] for u in bn_universe()}
    extra = {"1000NOT", "1000TOSHI", "ANSEM", "CRO", "DATA", "DRV", "VARIATIONAL", "WEN", "XTEN", "RAIL", "STABLECOINX", "H100", "BOT"}
    perps = [m for m in mk if m["market_type"] == "perp" and (m["symbol"] in hl_names or m["symbol"] in bn_bases or "1000" + m["symbol"] in bn_bases or m["symbol"] in extra)]
    print("lighter crypto perps", len(perps), flush=True)
    for i, m in enumerate(perps):
        sym, mid = m["symbol"], m["market_id"]
        pc, pf = D / "lighter" / "1d" / f"{sym}.csv", D / "lighter" / "funding" / f"{sym}.csv"
        if pc.exists() and pf.exists():
            continue
        c0 = int(m["created_at"]) // 1000
        rows, end = {}, int(time.time())
        for _ in range(6):
            r = lt_get(f"candles?market_id={mid}&resolution=1d&start_timestamp={c0 - 86400}&end_timestamp={end}&count_back=500")
            cs = (r or {}).get("c") or []
            if not cs:
                break
            for x in cs:
                rows[x["t"]] = [x["t"], x["o"], x["h"], x["l"], x["c"], x["v"], x["V"]]
            first = min(x["t"] for x in cs) // 1000
            if len(cs) < 500 or first <= c0:
                break
            end = first - 1
            time.sleep(0.3)
        _write(pc, ["t", "o", "h", "l", "c", "v", "qv"], [rows[k] for k in sorted(rows)])
        frows, end = {}, int(time.time())
        for _ in range(40):
            r = lt_get(f"fundings?market_id={mid}&resolution=1h&start_timestamp={c0 - 3600}&end_timestamp={end}&count_back=1000")
            fs = (r or {}).get("fundings") or []
            if not fs:
                break
            for x in fs:
                frows[x["timestamp"]] = [x["timestamp"] * 1000, (1 if x["direction"] == "long" else -1) * float(x["rate"]) / 100.0]
            first = min(x["timestamp"] for x in fs)
            if first <= c0 or first >= end:
                break
            end = first - 1
            time.sleep(0.3)
        _write(pf, ["t", "rate"], [frows[k] for k in sorted(frows)])
        if i % 10 == 0:
            print(f"  lighter-all {i}/{len(perps)} {sym} candles={len(rows)} funding={len(frows)}", flush=True)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("binance-1d", "all"):
        do_binance_1d()
    if what in ("binance-funding", "all"):
        do_binance_funding()
    if what in ("binance-1h", "all"):
        do_binance_1h()
    if what in ("hl", "all"):
        do_hl()
    if what in ("lighter", "all"):
        do_lighter()
    if what in ("lighter-new", "all"):
        do_lighter_new()
    if what in ("lighter-all", "all"):
        do_lighter_all()
    print("done", what, flush=True)
