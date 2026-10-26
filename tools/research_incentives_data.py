r"""Pull the public data behind research/setup-incentives.md into research/results/incentives-data.json.

Research only: public, unauthenticated reads (DefiLlama prices / OI / fees, CoinGecko public API, TxFlow /info,
Lighter public REST). No account, no key, no order.

    C:\Users\JensonRadjawali\AppData\Local\Programs\Python\Python312\python.exe tools\research_incentives_data.py

What it stores (all daily):
  prices   token USD close (DefiLlama coins chart, coingecko: ids), from first listing
  oi       open interest USD per perp venue (DefiLlama /summary/open-interest, free tier)
  fees     fees USD per perp venue (DefiLlama /summary/fees)
  lighter_volume_usd   Lighter exchange volume = CoinGecko /exchanges/lighter/volume_chart (BTC) x BTC price
                       (public CoinGecko only serves the last 365 days)
  txflow   platform snapshot: 24h volume, OI, per-market funding (TxFlow /info, public)
  lighter_rh / lighter_main   24h volume and OI snapshot from each Lighter public REST

Caveats the report repeats: DefiLlama's perp *volume* dimension is paid, so volume for older programs comes from
published figures (see research/setup-incentives.md), not from this file. Fees are a cross-check, not a volume.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "research" / "results" / "incentives-data.json"
UA = {"User-Agent": "lbot-incentives-research/1"}

TOKENS = {  # symbol: coingecko id (DefiLlama coins chart keys)
    "HYPE": "hyperliquid", "LIT": "lighter", "DYDX_ETH": "dydx", "DYDX_CHAIN": "dydx-chain",
    "AEVO": "aevo-exchange", "VRTX": "vertex-protocol", "DRIFT": "drift-protocol", "DIME": "paradex",
    "ASTER": "aster-2", "EDGE": "edgex", "BTC": "bitcoin",
}
OI_SLUGS = ["hyperliquid-perps", "dydx-v3", "dydx-v4", "aevo-perps", "drift-trade", "paradex-perps", "aster-perps",
            "lighter-perps", "lighter-robinhood-perps", "edgex-v2", "extended-perps", "grvt-perps"]
FEE_SLUGS = ["hyperliquid-perps", "dydx-v3", "dydx-v4", "drift-trade", "paradex-perps", "aster-perps",
             "lighter-perps", "lighter-robinhood-perps", "edgex-v2", "extended-perps", "vertex-perps"]


def get(url: str, body: dict | None = None, headers: dict | None = None, tries: int = 4):
    data = json.dumps(body).encode() if body is not None else None
    h = {**UA, **({"Content-Type": "application/json"} if body is not None else {}), **(headers or {})}
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < tries - 1:
                time.sleep(8 * (i + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))
    raise RuntimeError("unreachable")


def prices(cg_id: str, start: int = 1609459200) -> list[list[float]]:
    """Daily [ts, usd] from DefiLlama coins chart; 500 points per call."""
    out: list[list[float]] = []
    now = int(time.time())
    while start < now:
        d = get(f"https://coins.llama.fi/chart/coingecko:{cg_id}?start={start}&span=500&period=1d")
        rows = d.get("coins", {}).get(f"coingecko:{cg_id}", {}).get("prices", [])
        out += [[r["timestamp"], r["price"]] for r in rows]
        start += 500 * 86400
        time.sleep(0.3)
    seen, uniq = set(), []
    for ts, p in out:
        day = ts // 86400
        if day not in seen:
            seen.add(day)
            uniq.append([ts, p])
    return uniq


def llama_series(kind: str, slug: str) -> list[list[float]]:
    path = "open-interest" if kind == "oi" else "fees"
    q = "" if kind == "oi" else "?dataType=dailyFees"
    d = get(f"https://api.llama.fi/summary/{path}/{slug}{q}")
    return d.get("totalDataChart") or []


def lighter_volume_usd(btc: list[list[float]]) -> list[list[float]]:
    rows = get("https://api.coingecko.com/api/v3/exchanges/lighter/volume_chart?days=365")
    px = {int(ts) // 86400: p for ts, p in btc}
    out = []
    for ms, v in rows:
        day = int(ms) // 1000 // 86400
        p = px.get(day) or px.get(day - 1)
        if p:
            out.append([int(ms) // 1000, float(v) * p])
    return out


def txflow_snapshot() -> dict:
    h = {"x-api-version": "2026-08-16"}
    uni = get("https://rpc.txflow.com/info", {"type": "perpMeta"}, h)["data"]["universe"]
    mk = []
    for u in uni:
        try:
            c = get("https://rpc.txflow.com/info", {"type": "activeAssetCtx", "coin": str(u["index"])}, h)["data"]
        except Exception as e:  # noqa: BLE001 - one dead market must not stop the snapshot
            mk.append({"name": u.get("name"), "err": str(e)[:80]})
            continue
        mk.append({"name": u.get("name"), "index": u["index"], "dayNtlVlm": float(c.get("dayNtlVlm") or 0),
                   "oi_usd": float(c.get("openInterest") or 0) * float(c.get("markPx") or 0),
                   "funding": c.get("funding"), "markPx": c.get("markPx")})
        time.sleep(0.05)
    return {"t": time.time(), "markets": mk,
            "vol24": sum(m.get("dayNtlVlm", 0) for m in mk), "oi": sum(m.get("oi_usd", 0) for m in mk)}


def lighter_snapshot(base: str) -> dict:
    d = get(f"{base}/api/v1/exchangeStats")
    rows = d.get("order_book_stats", [])
    return {"t": time.time(), "markets": len(rows),
            "vol24_usd": sum(float(r.get("daily_quote_token_volume") or 0) for r in rows),
            "trades24": sum(int(r.get("daily_trades_count") or 0) for r in rows)}


LIGHTER_KINDS = ["volume", "open_interest", "maker_fee", "taker_fee", "trade_count", "account_count", "active_account_count",
                 "buyback_usdc"]


def lighter_metrics(base: str) -> dict:
    """Daily history from Lighter's own public exchangeMetrics (period=all). Mainnet starts 2025-01-17."""
    out = {}
    for k in LIGHTER_KINDS:
        try:
            d = get(f"{base}/api/v1/exchangeMetrics?period=all&kind={k}")
            out[k] = [[m["timestamp"], m["data"]] for m in d.get("metrics", [])]
        except Exception as e:  # noqa: BLE001
            out[k] = {"error": str(e)[:80]}
        time.sleep(0.3)
    return out


def pacifica_snapshot() -> dict:
    rows = get("https://api.pacifica.fi/api/v1/info/prices")["data"]
    return {"t": time.time(), "markets": len(rows), "vol24": sum(float(r["volume_24h"]) for r in rows),
            "oi": sum(float(r["open_interest"]) * float(r["mark"]) for r in rows)}


def paradex_snapshot() -> dict:
    rows = get("https://api.prod.paradex.trade/v1/markets/summary?market=ALL")["results"]
    perp = [r for r in rows if r["symbol"].endswith("-PERP")]
    return {"t": time.time(), "perp_markets": len(perp), "perp_vol24": sum(float(r["volume_24h"] or 0) for r in perp),
            "perp_oi": sum(float(r["open_interest"] or 0) * float(r["mark_price"] or 0) for r in perp),
            "other_vol24": sum(float(r["volume_24h"] or 0) for r in rows if r not in perp)}


def hyperliquid_snapshot() -> dict:
    m, c = get("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs"})
    return {"t": time.time(), "markets": len(c), "vol24": sum(float(x["dayNtlVlm"]) for x in c),
            "oi": sum(float(x["openInterest"]) * float(x["markPx"]) for x in c)}


def main() -> int:
    out: dict = {"fetched_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "prices": {}, "oi": {}, "fees": {}}
    for sym, cg in TOKENS.items():
        try:
            out["prices"][sym] = prices(cg)
            print(f"price {sym}: {len(out['prices'][sym])} days", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"price {sym}: FAILED {e}", flush=True)
    for slug in OI_SLUGS:
        try:
            out["oi"][slug] = llama_series("oi", slug)
            print(f"oi {slug}: {len(out['oi'][slug])}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"oi {slug}: FAILED {e}", flush=True)
    for slug in FEE_SLUGS:
        try:
            out["fees"][slug] = llama_series("fees", slug)
            print(f"fees {slug}: {len(out['fees'][slug])}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"fees {slug}: FAILED {e}", flush=True)
    try:
        out["lighter_volume_usd"] = lighter_volume_usd(out["prices"].get("BTC", []))
        print(f"lighter volume: {len(out['lighter_volume_usd'])} days", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"lighter volume FAILED {e}", flush=True)
    for name, fn in (("txflow", txflow_snapshot), ("pacifica", pacifica_snapshot), ("paradex", paradex_snapshot),
                     ("hyperliquid", hyperliquid_snapshot),
                     ("lighter_main", lambda: lighter_snapshot("https://mainnet.zklighter.elliot.ai")),
                     ("lighter_rh", lambda: lighter_snapshot("https://api.rh.lighter.xyz"))):
        try:
            out[name] = fn()
            print(f"{name}: ok", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"{name}: FAILED {e}", flush=True)
    for name, base in (("lighter_main_metrics", "https://mainnet.zklighter.elliot.ai"),
                       ("lighter_rh_metrics", "https://api.rh.lighter.xyz")):
        try:
            out[name] = lighter_metrics(base)
            print(f"{name}: ok", {k: (len(v) if isinstance(v, list) else v) for k, v in out[name].items()}, flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"{name}: FAILED {e}", flush=True)
    for slug in ("txflow-perps",):
        for kind in ("oi", "fees"):
            try:
                out.setdefault(kind, {})[slug] = llama_series(kind, slug)
            except Exception as e:  # noqa: BLE001
                print(f"{kind} {slug}: FAILED {e}", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out), encoding="utf-8")
    print("wrote", OUT, OUT.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
