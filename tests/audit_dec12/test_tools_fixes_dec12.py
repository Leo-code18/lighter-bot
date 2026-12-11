"""Fixes of the 12 Dec audit, area `tools` (tools-1, tools-2): the neighbouring cases."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import dn_gap_backtest as bt  # noqa: E402
import dn_market_scan as scan  # noqa: E402
from lbot.strategies import dn_gap  # noqa: E402


# ---------------------------------------------------------------------------------------------- tools-1
def _plain(gaps, dirs, hours):
    r = dn_gap.score(gaps[-hours:], dirs[-hours:], flip_bps=7.0)
    wk = max(r["hours"], 1) / 168.0
    return r["flips"] / wk, r["cost_usd"] / wk, r["net_usd"] / wk


def test_no_turn_on_the_boundary_changes_nothing():
    gaps = [0.001] * 4 + [-0.001] * 6
    dirs = [-1] * 4 + [1] * 6                       # the turn is inside the 6-hour window, at no boundary
    for hours in (5, 3):
        r = bt.evaluate(gaps, dirs, hours, turn_bps=7.0)
        assert (r["turns"], r["cost"], r["net"]) == pytest.approx(_plain(gaps, dirs, hours))


def test_a_window_as_long_as_the_history_has_no_boundary():
    gaps, dirs = [0.001] * 3 + [-0.001] * 3, [-1] * 3 + [1] * 3
    for hours in (6, 10):
        r = bt.evaluate(gaps, dirs, hours, turn_bps=7.0)
        assert (r["turns"], r["cost"], r["net"]) == pytest.approx(_plain(gaps, dirs, hours))


def test_an_entry_from_flat_on_the_boundary_costs_half_a_turn():
    gaps, dirs = [0.001] * 10, [0] * 5 + [-1] * 5
    r = bt.evaluate(gaps, dirs, 5, turn_bps=7.0)
    wk = 5 / 168.0
    assert r["turns"] * wk == pytest.approx(1.0)
    assert r["cost"] * wk == pytest.approx(0.35)
    assert r["net"] * wk == pytest.approx(5 * 0.001 / 100 * 1000 - 0.35)


# ---------------------------------------------------------------------------------------------- tools-2
DEEP = {"bids": [{"price": "99.99", "remaining_base_amount": "100"}],
        "asks": [{"price": "100.01", "remaining_base_amount": "100"}]}
THIN = {"bids": [{"price": "99.99", "remaining_base_amount": "1"}, {"price": "99.0", "remaining_base_amount": "1"}],
        "asks": [{"price": "100.01", "remaining_base_amount": "1"}, {"price": "101.0", "remaining_base_amount": "1"}]}


def _books(monkeypatch, capsys, thin_rh: set[int]) -> list[str]:
    import lbot.envs
    import lbot.marketdata
    calls = {}

    class FakeRest:
        def __init__(self, url):
            self.env = url

        async def __aenter__(self):
            return self

        async def close(self):
            pass

        async def get(self, path, params=None):
            if path == "/api/v1/orderBookDetails":
                return {"order_book_details": [{"symbol": "AAA", "market_id": 1, "size_decimals": 2,
                                                "market_type": "perp"}]}
            if path == "/api/v1/orderBookOrders":
                n = calls[self.env] = calls.get(self.env, 0) + 1
                return THIN if self.env == "rh" and n in thin_rh else DEEP
            if path == "/api/v1/recentTrades":
                return {"trades": [{"timestamp": 1000, "usd_amount": "10"}, {"timestamp": 2000, "usd_amount": "10"}]}
            raise AssertionError(path)

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(lbot.marketdata, "Rest", FakeRest)
    monkeypatch.setattr(lbot.envs, "get_env", lambda env: SimpleNamespace(rest=env))
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    asyncio.run(scan.books(["AAA"], samples=5, gap_s=0.0))
    out = capsys.readouterr().out.splitlines()
    return [ln for ln in out if ln.startswith("AAA")]


def test_an_always_deep_book_prints_its_costs_as_before(monkeypatch, capsys):
    rows = _books(monkeypatch, capsys, set())
    for row in rows:
        cells = row.split()
        assert cells[4:7] == ["1.00", "1.00", "1.00"] and "*" not in row and "n/a" not in row


def test_a_book_short_in_a_minority_of_samples_is_flagged(monkeypatch, capsys):
    rows = _books(monkeypatch, capsys, {2, 4})              # RH too thin for $200+ in 2 of 5 samples
    rh = next(r for r in rows if r.split()[1] == "RH")
    core = next(r for r in rows if r.split()[1] == "Core")
    assert rh.split()[4:7] == ["1.00*", "1.00*", "1.00*"]
    assert "*" not in core and "n/a" not in core
    for i in range(3):                                       # the cells keep their 13 columns: the table stays in line
        assert rh[31 + 13 * i:44 + 13 * i] == f"{'1.00*':>13}" and core[31 + 13 * i:44 + 13 * i] == f"{'1.00':>13}"
