"""Shared helpers for the funding-rate arbitrage research (tools/research_funding_*.py).

Research only: public, unauthenticated market-data endpoints. No accounts, no keys, no orders.

Conventions used everywhere:
  * rate_1h  = funding rate per HOUR as a plain fraction (1.25e-5 = 0.00125 %/h = the 0.01 %/8h baseline).
               Positive = longs pay shorts.
  * ts_ms    = settlement timestamp (ms, UTC) of that funding payment; position held across it pays/receives it.
  * coin     = normalised base ticker (see norm()), so BTC, kPEPE, 1000PEPE, xyz:TSLA -> BTC, PEPE, PEPE, TSLA.
"""
from __future__ import annotations

import csv
import re
import threading
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
RESEARCH = ROOT / "research"
DATA = RESEARCH / "data"
FUND = DATA / "funding"
PRICES = DATA / "prices"
BOOKS = DATA / "books"
for _p in (FUND, PRICES, BOOKS, FUND / "_logs"):
    _p.mkdir(parents=True, exist_ok=True)

HOUR_MS = 3_600_000
DAY_MS = 86_400_000

# DEX venues first (these are the ones a retail wallet-based trader would use), CEX last (reference only).
DEX_VENUES = ["hl", "lighter", "dydx", "aster", "backpack", "extended", "grvt", "orderly", "pacifica", "aevo", "paradex"]
CEX_VENUES = ["binance", "bybit", "okx"]
ALL_VENUES = DEX_VENUES + CEX_VENUES

FIELDS = ["coin", "sym", "ts_ms", "interval_h", "rate_period", "rate_1h"]


def norm(sym: str) -> str:
    """Normalise a venue-native base symbol to one canonical ticker."""
    s = sym.upper().strip()
    if ":" in s:  # Hyperliquid HIP-3 'xyz:TSLA' -> TSLA
        s = s.split(":", 1)[1]
    if s in ("KAS", "KNC", "KSM"):
        return s
    return re.sub(r"^(1000000|1000|1M|K)(?=[A-Z])", "", s)


class Limiter:
    """Thread-safe minimum-interval limiter (seconds between calls)."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            t = max(now, self._next)
            self._next = t + self.min_interval
        if t > now:
            time.sleep(t - now)


_tls = threading.local()


def session() -> requests.Session:
    s = getattr(_tls, "s", None)
    if s is None:
        s = requests.Session()
        s.headers["User-Agent"] = "Mozilla/5.0 (research; public market data)"
        _tls.s = s
    return s


def http(method: str, url: str, limiter: Limiter | None = None, retries: int = 6, **kw):
    """GET/POST with back-off on 429/5xx. Returns parsed JSON, or raises after retries."""
    kw.setdefault("timeout", 30)
    last = None
    for attempt in range(retries):
        if limiter:
            limiter.wait()
        try:
            r = session().request(method, url, **kw)
            if r.status_code in (429, 418, 403, 503, 502, 504, 500, 520, 522):
                last = f"HTTP {r.status_code}"
                time.sleep(min(60, 2 ** attempt * (3 if r.status_code in (429, 418) else 1)))
                continue
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:  # noqa: PERF203
            last = repr(e)[:160]
            time.sleep(min(30, 2 ** attempt))
    raise RuntimeError(f"{url} failed: {last}")


def infer_intervals(rows: list[tuple[int, float]]) -> list[tuple[int, int, float]]:
    """rows = [(ts_ms, rate_period)] ascending. Returns [(ts_ms, interval_h, rate_period)] with the
    interval inferred from the gap to the previous settlement (first row uses the next gap), clamped to 1..8 h."""
    out = []
    n = len(rows)
    for i, (ts, r) in enumerate(rows):
        if i > 0:
            gap = (ts - rows[i - 1][0]) / HOUR_MS
        elif n > 1:
            gap = (rows[1][0] - ts) / HOUR_MS
        else:
            gap = 8
        iv = max(1, min(8, int(round(gap)))) if gap >= 0.5 else 1
        out.append((ts, iv, r))
    return out


def write_rows(path: Path, rows: list[list]) -> None:
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(FIELDS)
        w.writerows(rows)


def load_funding(venue: str) -> dict[str, dict[int, float]]:
    """coin -> {hour_ts_ms: rate_1h SETTLEMENT-hour value}. For 8h venues, only the settlement hours are present
    (use accrual() for a smoothed per-hour series). If a coin has two native symbols, the one with more rows wins."""
    p = FUND / f"{venue}.csv"
    per_sym: dict[tuple[str, str], dict[int, float]] = {}
    if not p.exists():
        return {}
    with p.open(newline="") as f:
        for r in csv.DictReader(f):
            h = int(round(int(r["ts_ms"]) / HOUR_MS)) * HOUR_MS
            per_sym.setdefault((r["coin"], r["sym"]), {})[h] = float(r["rate_1h"])
    out: dict[str, dict[int, float]] = {}
    for (coin, _sym), d in per_sym.items():
        if coin not in out or len(d) > len(out[coin]):
            out[coin] = d
    return out


def load_intervals(venue: str) -> dict[str, int]:
    """coin -> modal interval hours."""
    p = FUND / f"{venue}.csv"
    cnt: dict[str, dict[int, int]] = {}
    if not p.exists():
        return {}
    with p.open(newline="") as f:
        for r in csv.DictReader(f):
            d = cnt.setdefault(r["coin"], {})
            iv = int(r["interval_h"])
            d[iv] = d.get(iv, 0) + 1
    return {c: max(d, key=d.get) for c, d in cnt.items()}


def load_symmap(venue: str) -> dict[str, str]:
    """coin -> native symbol (the one with the most funding rows in the cache)."""
    p = FUND / f"{venue}.csv"
    cnt: dict[tuple[str, str], int] = {}
    if not p.exists():
        return {}
    with p.open(newline="") as f:
        for r in csv.DictReader(f):
            k = (r["coin"], r["sym"])
            cnt[k] = cnt.get(k, 0) + 1
    best: dict[str, tuple[int, str]] = {}
    for (c, s), n in cnt.items():
        if c not in best or n > best[c][0]:
            best[c] = (n, s)
    return {c: s for c, (n, s) in best.items()}
