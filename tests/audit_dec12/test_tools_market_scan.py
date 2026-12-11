"""Audit dec12, area `tools`: tools/dn_market_scan.py (--books, with a fake public REST; no network)."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import dn_market_scan as scan  # noqa: E402

DEEP = {"bids": [{"price": "99.99", "remaining_base_amount": "100"}],
        "asks": [{"price": "100.01", "remaining_base_amount": "100"}]}
THIN = {"bids": [{"price": "99.99", "remaining_base_amount": "1"}, {"price": "99.0", "remaining_base_amount": "1"}],
        "asks": [{"price": "100.01", "remaining_base_amount": "1"}, {"price": "101.0", "remaining_base_amount": "1"}]}


class FakeRest:
    calls: dict = {}

    def __init__(self, url):
        self.env = url

    async def __aenter__(self):
        return self

    async def close(self):
        pass

    async def get(self, path, params=None):
        if path == "/api/v1/orderBookDetails":
            return {"order_book_details": [{"symbol": "AAA", "market_id": 1, "size_decimals": 2, "market_type": "perp"}]}
        if path == "/api/v1/orderBookOrders":
            n = FakeRest.calls[self.env] = FakeRest.calls.get(self.env, 0) + 1
            if self.env == "rh" and n > 1:           # the RH book: deep once, then four times too thin for $1,000
                return THIN
            return DEEP
        if path == "/api/v1/recentTrades":
            return {"trades": [{"timestamp": 1000, "usd_amount": "10"}, {"timestamp": 2000, "usd_amount": "10"}]}
        raise AssertionError(path)


def test_books_does_not_report_a_taker_cost_for_a_size_the_book_mostly_could_not_fill(monkeypatch, capsys):
    """LOW. `--books` (books(), tools/dn_market_scan.py:259-262) appends a sample's taker cost for a size only when
    walk_book() could fill that size, and prints the median of the samples that could. A book that held less than
    $1,000 in 4 of 5 samples is printed with the cost of the one deep sample (here 1.00 bps, the same as a book
    that is always deep), with nothing saying the size was unfillable 80% of the time.

    Why it matters: the module and docs/delta-neutral.md section 11 tell the owner to "check the books of a
    candidate with --books before using it"; the column is the only liquidity check of either leg. Dropping the
    failures makes a thin book (VVV: touch $16) look as cheap to cross as a deep one: the paper model of choice is
    more favourable than the real exchange.

    Where: tools/dn_market_scan.py:259-262 (books), and the median at :280/:289.
    Fix: count the samples where a size could not be filled and print them (e.g. "1.00 (4/5 short)"), or treat an
    unfillable sample as +inf so the median shows "n/a" once half the samples could not fill the size.
    """
    import lbot.envs
    import lbot.marketdata

    FakeRest.calls = {}
    monkeypatch.setattr(lbot.marketdata, "Rest", FakeRest)
    monkeypatch.setattr(lbot.envs, "get_env", lambda env: SimpleNamespace(rest=env))

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    asyncio.run(scan.books(["AAA"], samples=5, gap_s=0.0))
    out = capsys.readouterr().out.splitlines()
    rh = next(line for line in out if line.startswith("AAA") and line.split()[1] == "RH").split()
    taker_1000 = rh[6]
    assert taker_1000.lower() in ("nan", "n/a", "-") or "short" in " ".join(rh), (
        f"the RH book could not fill $1,000 in 4 of 5 samples, yet --books prints a taker cost of {taker_1000} bps: "
        f"{' '.join(rh)}")
