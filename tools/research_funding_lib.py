"""Shared model for the funding-arb research: fee table, funding grid loader, slippage lookup, cost model.

Everything here is derived from public data cached by research_funding_fetch.py / research_funding_books.py.
Rates are per hour as plain fractions; positive funding = longs pay shorts.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_funding_common import BOOKS, FUND, HOUR_MS, DAY_MS  # noqa: E402

# (taker_bps, maker_bps) at the BASE tier a $2k retail account would sit in. Tags in the report:
#  C = read on the venue's own docs 2026-10-26/27 ; R = third-party report ; A = assumption.
FEES = {
    "hl": (4.5, 1.5),        # C hyperliquid.gitbook.io/hyperliquid-docs/trading/fees (perps, tier 0); spot is 7.0/4.0
    "lighter": (0.0, 0.0),   # C docs.lighter.xyz trading-fees, Standard account (300 ms taker/cancel delay)
    "dydx": (5.0, 1.0),      # C docs.dydx.exchange/introduction-trading_fees (tier 1)
    "aster": (4.0, 0.0),     # C docs.asterdex.com perps fees, Crypto-General (Group B 10 bps; RWA 1.25 bps)
    "backpack": (5.0, 2.0),  # C support.backpack.exchange/exchange/trading/trading-fees.md, Tier 1 (futures 0.05% taker / 0.02% maker)
    "extended": (2.5, 0.0),  # C docs.extended.exchange trading-fees-and-rebates (RWA taker 1.0)
    "grvt": (4.5, 0.0),      # R third-party (maker -0.0001%, taker 0.045%)
    "orderly": (5.0, 2.0),   # A not read
    "pacifica": (4.0, 1.5),  # C docs.pacifica.fi trading-fees tier 1
    "aevo": (8.0, 5.0),      # C aevo.xyz docs perpetuals-fees (standard)
    "paradex": (0.0, 0.0),   # C docs.paradex.trade trading-fees: Retail orders 0/0 (UI or interactive-JWT API; 30 orders/min cap)
    "binance": (5.0, 2.0),   # R base VIP0 (reference only)
    "bybit": (5.5, 2.0),     # R base (reference only)
    "okx": (5.0, 2.0),       # R base (reference only)
}

# one-way default slippage (bps, includes half the spread) at $2k notional when no snapshot exists:
DEFAULT_SLIP = 2.0


def load_slippage() -> dict[tuple[str, str], dict[int, float]]:
    """(venue, coin) -> {notional: slip_bps} using the latest snapshot per pair in books/slippage.csv."""
    p = BOOKS / "slippage.csv"
    out: dict[tuple[str, str], dict[int, float]] = {}
    if not p.exists():
        return out
    with p.open(newline="") as f:
        for r in csv.DictReader(f):
            d = {}
            for k, v in r.items():
                if k.startswith("slip_") and v not in ("", None):
                    d[int(k[5:])] = float(v)
            d["spread"] = float(r["spread_bps"]) if r["spread_bps"] else None
            d["depth10"] = float(r["depth10_usd"]) if r["depth10_usd"] else None
            out[(r["venue"], r["coin"])] = d  # later rows overwrite earlier ones
    return out


def slip_bps(slip: dict, venue: str, coin: str, notional: float = 2000.0) -> float | None:
    d = slip.get((venue, coin))
    if not d:
        return None
    ks = sorted(k for k in d if isinstance(k, int))
    if not ks:
        return None
    # pick the nearest not-below notional; if none (book too thin) -> None
    for k in ks:
        if k >= notional:
            return d[k]
    return None


def round_trip_cost(a: str, b: str, coin: str, slip: dict | None = None, notional: float = 2000.0,
                    maker_a: bool = False, maker_b: bool = False, slip_mult: float = 1.0) -> float:
    """Round-trip (open + close, both legs) cost as a FRACTION of one leg's notional. Taker/taker by default."""
    fa = FEES[a][1 if maker_a else 0]
    fb = FEES[b][1 if maker_b else 0]
    sa = sb = DEFAULT_SLIP
    if slip is not None:
        x, y = slip_bps(slip, a, coin, notional), slip_bps(slip, b, coin, notional)
        sa = DEFAULT_SLIP if x is None else x
        sb = DEFAULT_SLIP if y is None else y
    sa = 0.0 if maker_a else sa
    sb = 0.0 if maker_b else sb
    return 2.0 * (fa + fb + slip_mult * (sa + sb)) / 1e4


def window(days: int = 180) -> tuple[int, int]:
    """(t0_ms, t1_ms) hour-aligned window ending at the latest settlement common to the hourly venues."""
    latest = 0
    for v in ("hl", "lighter", "extended", "dydx"):
        p = FUND / f"{v}.csv"
        if not p.exists():
            continue
        with p.open("rb") as f:  # tail of the file is enough: every coin ends at the latest settlement
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 20000))
            for line in f.read().decode(errors="ignore").splitlines()[1:]:
                parts = line.split(",")
                if len(parts) == 6 and parts[2].isdigit():
                    latest = max(latest, int(parts[2]))
        if latest:
            break
    t1 = int(round(latest / HOUR_MS)) * HOUR_MS
    return t1 - days * DAY_MS, t1


def load_grid(venues: list[str], days: int = 180, t1_ms: int | None = None, coins: set[str] | None = None):
    """-> (H, acc, pay, iv)
      H   : np.int64 hour timestamps ms (len N)
      acc : {(venue, coin): float array len N}  per-hour accrual rate (8h rates spread over their interval); NaN = no data
      pay : {(venue, coin): float array len N}  lumpy settlement payment fraction at the settlement hour, 0 otherwise; NaN = no data
      iv  : {(venue, coin): int} modal funding interval (hours)
    """
    if t1_ms is None:
        t1_ms = window(days)[1]
    t0 = t1_ms - days * DAY_MS
    N = days * 24 + 1
    H = t0 + np.arange(N, dtype=np.int64) * HOUR_MS
    acc, pay, ivs = {}, {}, {}
    for v in venues:
        p = FUND / f"{v}.csv"
        if not p.exists():
            continue
        rows: dict[tuple[str, str], list] = {}
        with p.open(newline="") as f:
            for r in csv.DictReader(f):
                if coins is not None and r["coin"] not in coins:
                    continue
                ts = int(r["ts_ms"])
                if ts < t0 - 8 * HOUR_MS or ts > t1_ms:
                    continue
                rows.setdefault((r["coin"], r["sym"]), []).append((ts, int(r["interval_h"]), float(r["rate_1h"])))
        best: dict[str, tuple[int, str]] = {}
        for (c, s), lst in rows.items():
            if c not in best or len(lst) > best[c][0]:
                best[c] = (len(lst), s)
        for c, (_n, s) in best.items():
            a = np.full(N, np.nan)
            q = np.full(N, np.nan)
            ivc: dict[int, int] = {}
            for ts, iv, r1 in sorted(rows[(c, s)]):
                i = int(round((ts - t0) / HOUR_MS))
                ivc[iv] = ivc.get(iv, 0) + 1
                if v == "paradex":  # sampled stream: hold the sample for the sampling step, continuous accrual
                    step = 6
                    lo, hi = max(i, 0), min(i + step, N)
                    if lo < hi:
                        a[lo:hi] = r1
                        q[lo:hi] = r1
                    continue
                lo, hi = max(i - iv + 1, 0), min(i + 1, N)
                if lo < hi:
                    a[lo:hi] = r1
                if 0 <= i < N:
                    q[i] = r1 * iv
                # fill non-settlement hours of the interval with 0 payment (known coverage)
                if iv > 1:
                    lo2 = max(i - iv + 1, 0)
                    for j in range(lo2, min(i, N)):
                        if np.isnan(q[j]):
                            q[j] = 0.0
            if np.isfinite(a).sum() < 24:
                continue
            acc[(v, c)] = a
            pay[(v, c)] = q
            ivs[(v, c)] = max(ivc, key=ivc.get) if ivc else 1
    return H, acc, pay, ivs
