"""Pull public funding-rate HISTORY for perp venues into research/data/funding/<venue>.csv.

    python tools/research_funding_fetch.py --venues hl,lighter,dydx,aster,backpack,extended,grvt,orderly,pacifica,aevo
    python tools/research_funding_fetch.py --venues binance,bybit,okx --days 185
    python tools/research_funding_fetch.py --venues paradex --days 90 --paradex-step-h 4

Public, unauthenticated GETs/POSTs only. Resumable: finished native symbols are recorded in <venue>.done.
Columns: coin, sym, ts_ms, interval_h, rate_period, rate_1h  (see research_funding_common.py for conventions).

Venue notes (verified against live responses on 2026-10-27):
  hl        POST api.hyperliquid.xyz/info {"type":"fundingHistory"}, 500 rows/page, hourly; HIP-3 dexes as 'dex:SYM'.
  lighter   GET /api/v1/fundings?resolution=1h, <=750 rows/call; 'rate' is PERCENT/h magnitude, direction=short => negative.
  dydx      indexer /v4/historicalFunding/{ticker}, hourly, newest first, paged with effectiveBeforeOrAt.
  aster     Binance-style /fapi/v1/fundingRate, 4h/8h (interval inferred from timestamp gaps).
  backpack  /api/v1/fundingRates, hourly, newest first, offset paging.
  extended  /api/v1/info/{market}/funding, hourly, newest first, paged by endTime.
  grvt      POST market-data.grvt.io/full/v1/funding, 8h, rate is PERCENT per interval.
  orderly   /v1/public/funding_rate_history, 8h, fraction per 8h, page param (60/page).
  pacifica  /api/v1/funding_rate/history, hourly, cursor paging.
  aevo      /funding-history, hourly, ns timestamps, <=~200 rows per call.
  paradex   /v1/funding/data is a 5-second stream; we SAMPLE funding_rate (per 8 h) every N hours (limited fidelity).
  binance/bybit/okx  reference CEX data only (8h; OKX keeps ~3 months).
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from research_funding_common import (DAY_MS, FUND, HOUR_MS, Limiter, http, infer_intervals, norm,  # noqa: E402
                                     write_rows)

NOW_MS = int(time.time() * 1000)
LOCK = threading.Lock()


def iso_ms(s: str) -> int:
    s = s.replace("Z", "")
    if "." in s:
        d = datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%f")
    else:
        d = datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
    return int(d.replace(tzinfo=timezone.utc).timestamp() * 1000)


def out_rows(coin: str, sym: str, rows: list[tuple[int, float]], start_ms: int, fixed_iv: int | None = None):
    rows = sorted({ts: r for ts, r in rows}.items())
    if fixed_iv:
        trip = [(ts, fixed_iv, r) for ts, r in rows]
    else:
        trip = infer_intervals(rows)
    return [[coin, sym, ts, iv, f"{r:.10g}", f"{r / iv:.10g}"] for ts, iv, r in trip if ts >= start_ms]


# ---------------------------------------------------------------- venue adapters: markets() -> [(coin, sym)], fetch(sym)->rows

class Venue:
    name = ""
    workers = 4
    interval = 0.2

    def __init__(self, start_ms: int):
        self.start_ms = start_ms
        self.lim = Limiter(self.interval)

    def markets(self) -> list[tuple[str, str]]:
        raise NotImplementedError

    def fetch(self, sym: str) -> tuple[list[tuple[int, float]], int | None]:
        """-> ([(ts_ms, rate_per_period)], fixed_interval_h or None)"""
        raise NotImplementedError


class HL(Venue):
    name = "hl"
    workers = 1
    interval = 1.45  # fundingHistory weight ~27 of the 1200/min IP budget

    def markets(self):
        out = []
        meta = http("POST", "https://api.hyperliquid.xyz/info", self.lim, json={"type": "meta"})
        out += [(norm(u["name"]), u["name"]) for u in meta["universe"] if not u.get("isDelisted")]
        dexs = http("POST", "https://api.hyperliquid.xyz/info", self.lim, json={"type": "perpDexs"})
        for d in dexs:
            if not d:
                continue
            m = http("POST", "https://api.hyperliquid.xyz/info", self.lim, json={"type": "meta", "dex": d["name"]})
            out += [(norm(u["name"]), u["name"]) for u in m["universe"] if not u.get("isDelisted")]
        return out

    def fetch(self, sym):
        rows, cur = [], self.start_ms
        while True:
            r = http("POST", "https://api.hyperliquid.xyz/info", self.lim,
                     json={"type": "fundingHistory", "coin": sym, "startTime": cur})
            if not r:
                break
            rows += [(int(round(x["time"] / HOUR_MS)) * HOUR_MS, float(x["fundingRate"])) for x in r]
            if len(r) < 500:
                break
            cur = r[-1]["time"] + 1
        return rows, 1


class Lighter(Venue):
    name = "lighter"
    workers = 2
    interval = 0.6  # Standard-tier REST limit is 60 req/min per IP

    B = "https://mainnet.zklighter.elliot.ai/api/v1/"

    def markets(self):
        books = http("GET", self.B + "orderBooks", self.lim)["order_books"]
        self._id = {}
        out = []
        for x in books:
            if x["market_type"] == "perp":  # include inactive: history still useful
                self._id[x["symbol"]] = x["market_id"]
                out.append((norm(x["symbol"]), x["symbol"]))
        return out

    def fetch(self, sym):
        mid = self._id[sym]
        rows = []
        s = self.start_ms // 1000
        end = NOW_MS // 1000
        while s < end:
            e = min(end, s + 30 * 86400)
            r = http("GET", self.B + "fundings", self.lim,
                     params=dict(market_id=mid, resolution="1h", start_timestamp=s, end_timestamp=e, count_back=0))
            for x in r.get("fundings", []):
                v = float(x["rate"]) / 100.0
                rows.append((x["timestamp"] * 1000, -v if x["direction"] == "short" else v))
            s = e
        return rows, 1


class Dydx(Venue):
    name = "dydx"
    workers = 2
    interval = 0.3

    B = "https://indexer.dydx.trade/v4/"

    def markets(self):
        d = http("GET", self.B + "perpetualMarkets", self.lim)["markets"]
        return [(norm(k.split("-")[0]), k) for k, v in d.items() if v["status"] == "ACTIVE"]

    def fetch(self, sym):
        rows, before = [], None
        while True:
            p = {"limit": 1000}
            if before:
                p["effectiveBeforeOrAt"] = before
            r = http("GET", self.B + f"historicalFunding/{sym}", self.lim, params=p)["historicalFunding"]
            if not r:
                break
            for x in r:
                rows.append((int(round(iso_ms(x["effectiveAt"]) / HOUR_MS)) * HOUR_MS, float(x["rate"])))
            oldest = min(iso_ms(x["effectiveAt"]) for x in r)
            if oldest <= self.start_ms or len(r) < 1000:
                break
            before = datetime.fromtimestamp((oldest - 1) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        return rows, 1


class Aster(Venue):
    name = "aster"
    workers = 3
    interval = 0.3

    B = "https://fapi.asterdex.com/fapi/v1/"

    def markets(self):
        a = http("GET", self.B + "exchangeInfo", self.lim)["symbols"]
        return [(norm(s["baseAsset"]), s["symbol"]) for s in a if s["quoteAsset"] == "USDT" and s["status"] == "TRADING"]

    def fetch(self, sym):
        rows, cur = [], self.start_ms
        while True:
            r = http("GET", self.B + "fundingRate", self.lim, params=dict(symbol=sym, startTime=cur, limit=1000))
            if not r:
                break
            rows += [(int(round(x["fundingTime"] / HOUR_MS)) * HOUR_MS, float(x["fundingRate"])) for x in r]
            if len(r) < 1000:
                break
            cur = r[-1]["fundingTime"] + 1
        return rows, None


class Backpack(Venue):
    name = "backpack"
    workers = 2
    interval = 0.3

    B = "https://api.backpack.exchange/api/v1/"

    def markets(self):
        m = http("GET", self.B + "markets", self.lim)
        return [(norm(x["baseSymbol"]), x["symbol"]) for x in m if x.get("marketType") == "PERP"]

    def fetch(self, sym):
        rows, off = [], 0
        while True:
            r = http("GET", self.B + "fundingRates", self.lim, params=dict(symbol=sym, limit=1000, offset=off))
            if not r:
                break
            ts = [iso_ms(x["intervalEndTimestamp"]) for x in r]
            rows += [(int(round(t / HOUR_MS)) * HOUR_MS, float(x["fundingRate"])) for t, x in zip(ts, r)]
            if min(ts) <= self.start_ms or len(r) < 1000:
                break
            off += len(r)
        return rows, 1


class Extended(Venue):
    name = "extended"
    workers = 3
    interval = 0.25

    B = "https://api.starknet.extended.exchange/api/v1/info/"

    def markets(self):
        m = http("GET", self.B + "markets", self.lim)["data"]
        return [(norm(x["assetName"]), x["name"]) for x in m if x["status"] == "ACTIVE"]

    def fetch(self, sym):
        rows, end = [], NOW_MS
        while end > self.start_ms:
            r = http("GET", self.B + f"{sym}/funding", self.lim, params=dict(startTime=self.start_ms, endTime=end))["data"]
            if not r:
                break
            rows += [(int(round(x["T"] / HOUR_MS)) * HOUR_MS, float(x["f"])) for x in r]
            oldest = min(x["T"] for x in r)
            if len(r) < 1000 or oldest <= self.start_ms:
                break
            end = oldest - 1
        return rows, 1


class Grvt(Venue):
    name = "grvt"
    workers = 2
    interval = 0.3

    def markets(self):
        r = http("POST", "https://market-data.grvt.io/full/v1/all_instruments", self.lim, json={"is_active": True})["result"]
        return [(norm(i["base"]), i["instrument"]) for i in r if i["kind"] == "PERPETUAL"]

    def fetch(self, sym):
        rows, cursor = [], None
        while True:
            body = {"instrument": sym, "start_time": str(self.start_ms * 10**6), "end_time": str(NOW_MS * 10**6), "limit": 1000}
            if cursor:
                body["cursor"] = cursor
            r = http("POST", "https://market-data.grvt.io/full/v1/funding", self.lim, json=body)
            for x in r.get("result", []):
                rows.append((int(round(int(x["funding_time"]) / 10**6 / HOUR_MS)) * HOUR_MS, float(x["funding_rate"]) / 100.0))
            cursor = r.get("next")
            if not cursor or not r.get("result"):
                break
        return rows, None


class Orderly(Venue):
    name = "orderly"
    workers = 2
    interval = 0.3

    B = "https://api.orderly.org/v1/public/"

    def markets(self):
        o = http("GET", self.B + "info", self.lim)["data"]["rows"]
        return [(norm(x["symbol"].split("_")[1]), x["symbol"]) for x in o]

    def fetch(self, sym):
        rows, page = [], 1
        while True:
            r = http("GET", self.B + "funding_rate_history", self.lim, params=dict(symbol=sym, page=page))["data"]
            rs = r.get("rows", [])
            if not rs:
                break
            rows += [(int(round(x["funding_rate_timestamp"] / HOUR_MS)) * HOUR_MS, float(x["funding_rate"])) for x in rs]
            if min(x["funding_rate_timestamp"] for x in rs) <= self.start_ms or page * r["meta"]["records_per_page"] >= r["meta"]["total"]:
                break
            page += 1
        return rows, 8


class Pacifica(Venue):
    name = "pacifica"
    workers = 2
    interval = 0.4

    B = "https://api.pacifica.fi/api/v1/"

    def markets(self):
        r = http("GET", self.B + "info", self.lim)["data"]
        return [(norm(x["symbol"]), x["symbol"]) for x in r]

    def fetch(self, sym):
        rows, cur = [], None
        while True:
            p = {"symbol": sym, "limit": 4000}
            if cur:
                p["cursor"] = cur
            r = http("GET", self.B + "funding_rate/history", self.lim, params=p)
            d = r.get("data", [])
            rows += [(int(round(x["created_at"] / HOUR_MS)) * HOUR_MS, float(x["funding_rate"])) for x in d]
            if not d or not r.get("has_more") or min(x["created_at"] for x in d) <= self.start_ms:
                break
            cur = r["next_cursor"]
        return rows, 1


class Aevo(Venue):
    name = "aevo"
    workers = 2
    interval = 0.4

    B = "https://api.aevo.xyz/"

    def markets(self):
        r = http("GET", self.B + "markets?instrument_type=PERPETUAL", self.lim)
        return [(norm(x["underlying_asset"]), x["instrument_name"]) for x in r if x.get("is_active")]

    def fetch(self, sym):
        rows, e = [], NOW_MS  # returns the newest `limit` (<=500) rows inside the window -> page backwards
        while e > self.start_ms:
            r = http("GET", self.B + "funding-history", self.lim,
                     params=dict(instrument_name=sym, start_time=self.start_ms * 10**6, end_time=e * 10**6, limit=500)).get("funding_history", [])
            if not r:
                break
            ts = [int(x[1]) // 10**6 for x in r]
            rows += [(int(round(t / HOUR_MS)) * HOUR_MS, float(x[2])) for t, x in zip(ts, r)]
            if len(r) < 500 or min(ts) <= self.start_ms:
                break
            e = min(ts) - 1
        return rows, 1


class Paradex(Venue):
    name = "paradex"
    workers = 3
    interval = 0.15
    step_h = 4

    B = "https://api.prod.paradex.trade/v1/"

    def markets(self):
        r = http("GET", self.B + "markets", self.lim)["results"]
        return [(norm(x["base_currency"]), x["symbol"]) for x in r if x["asset_kind"] == "PERP"]

    def fetch(self, sym):
        rows = []
        t = (self.start_ms // HOUR_MS) * HOUR_MS
        while t < NOW_MS - HOUR_MS:
            r = http("GET", self.B + "funding/data", self.lim,
                     params=dict(market=sym, start_at=t, end_at=t + 10 * 60_000, page_size=1)).get("results", [])
            if r:
                rows.append((t, float(r[0]["funding_rate"])))  # per 8 h
            t += self.step_h * HOUR_MS
        return rows, 8


class Binance(Venue):
    name = "binance"
    workers = 3
    interval = 0.15

    B = "https://fapi.binance.com/fapi/v1/"

    def markets(self):
        a = http("GET", self.B + "exchangeInfo", self.lim)["symbols"]
        return [(norm(s["baseAsset"]), s["symbol"]) for s in a
                if s["quoteAsset"] == "USDT" and s["status"] == "TRADING" and s["contractType"] == "PERPETUAL"]

    def fetch(self, sym):
        rows, cur = [], self.start_ms
        while True:
            r = http("GET", self.B + "fundingRate", self.lim, params=dict(symbol=sym, startTime=cur, limit=1000))
            if not r:
                break
            rows += [(int(round(x["fundingTime"] / HOUR_MS)) * HOUR_MS, float(x["fundingRate"])) for x in r]
            if len(r) < 1000:
                break
            cur = r[-1]["fundingTime"] + 1
        return rows, None


class Bybit(Venue):
    name = "bybit"
    workers = 3
    interval = 0.12

    B = "https://api.bybit.com/v5/market/"

    def markets(self):
        r = http("GET", self.B + "instruments-info", self.lim, params=dict(category="linear", limit=1000))["result"]["list"]
        return [(norm(s["baseCoin"]), s["symbol"]) for s in r
                if s["quoteCoin"] == "USDT" and s["status"] == "Trading" and s["contractType"] == "LinearPerpetual"]

    def fetch(self, sym):
        rows, end = [], NOW_MS
        while end > self.start_ms:
            r = http("GET", self.B + "funding/history", self.lim,
                     params=dict(category="linear", symbol=sym, startTime=self.start_ms, endTime=end, limit=200))["result"]["list"]
            if not r:
                break
            rows += [(int(round(int(x["fundingRateTimestamp"]) / HOUR_MS)) * HOUR_MS, float(x["fundingRate"])) for x in r]
            oldest = min(int(x["fundingRateTimestamp"]) for x in r)
            if len(r) < 200 or oldest <= self.start_ms:
                break
            end = oldest - 1
        return rows, None


class Okx(Venue):
    name = "okx"
    workers = 2
    interval = 0.25

    B = "https://www.okx.com/api/v5/public/"

    def markets(self):
        r = http("GET", self.B + "instruments?instType=SWAP", self.lim)["data"]
        return [(norm(s["ctValCcy"]), s["instId"]) for s in r if s["settleCcy"] == "USDT" and s["state"] == "live"]

    def fetch(self, sym):
        rows, after = [], None
        while True:
            p = {"instId": sym, "limit": 100}
            if after:
                p["after"] = after
            r = http("GET", self.B + "funding-rate-history", self.lim, params=p).get("data", [])
            if not r:
                break
            rows += [(int(round(int(x["fundingTime"]) / HOUR_MS)) * HOUR_MS, float(x["realizedRate"] or x["fundingRate"])) for x in r]
            oldest = min(int(x["fundingTime"]) for x in r)
            if oldest <= self.start_ms or len(r) < 100:
                break
            after = str(oldest)
        return rows, None


VENUES = {c.name: c for c in (HL, Lighter, Dydx, Aster, Backpack, Extended, Grvt, Orderly, Pacifica, Aevo, Paradex,
                              Binance, Bybit, Okx)}


def run(name: str, days: int, only: set[str] | None, universe: set[str] | None, paradex_step: int) -> None:
    start_ms = (NOW_MS - days * DAY_MS) // HOUR_MS * HOUR_MS
    v = VENUES[name](start_ms)
    if name == "paradex":
        v.step_h = paradex_step
    path = FUND / f"{name}.csv"
    done_p = FUND / f"{name}.done"
    done = set(done_p.read_text().split("\n")) if done_p.exists() else set()
    mk = v.markets()
    if universe is not None:
        mk = [(c, s) for c, s in mk if c in universe]
    if only:
        mk = [(c, s) for c, s in mk if c in only or s in only]
    todo = [(c, s) for c, s in mk if s not in done]
    print(f"[{name}] {len(mk)} markets, {len(todo)} to fetch, start {datetime.fromtimestamp(start_ms/1000, tz=timezone.utc):%Y-%m-%d}", flush=True)
    n_done = [0]

    def job(cs):
        coin, sym = cs
        try:
            rows, fixed = v.fetch(sym)
            res = out_rows(coin, sym, rows, start_ms, fixed)
        except Exception as e:  # noqa: BLE001
            print(f"[{name}] FAIL {sym}: {e!r}"[:200], flush=True)
            return
        with LOCK:
            if res:
                write_rows(path, res)
            with done_p.open("a") as f:
                f.write(sym + "\n")
            n_done[0] += 1
            if n_done[0] % 10 == 0 or n_done[0] == len(todo):
                print(f"[{name}] {n_done[0]}/{len(todo)} last={sym} rows={len(res)}", flush=True)

    with ThreadPoolExecutor(max_workers=v.workers) as ex:
        list(ex.map(job, todo))
    print(f"[{name}] DONE", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--venues", required=True)
    ap.add_argument("--days", type=int, default=185)
    ap.add_argument("--only", default="", help="comma list of coins/native symbols")
    ap.add_argument("--universe-file", default="", help="json list of normalised coins to restrict to")
    ap.add_argument("--paradex-step-h", type=int, default=4)
    a = ap.parse_args()
    only = set(a.only.split(",")) if a.only else None
    uni = set(json.load(open(a.universe_file))) if a.universe_file else None
    for name in a.venues.split(","):
        run(name, a.days, only, uni, a.paradex_step_h)


if __name__ == "__main__":
    main()
