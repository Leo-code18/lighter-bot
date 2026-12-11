"""Fixes of the 12 Dec audit, area `funding` (funding-1, funding-2): the neighbouring cases that must keep working."""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # tests/: dn_fixtures, test_dn_gap helpers

from dn_fixtures import Clock, build_pair                    # noqa: E402
from test_dn_gap import HOUR0, gap_cfg                       # noqa: E402

from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook   # noqa: E402
from lbot.strategies.dn_report import analyse                  # noqa: E402


def _f(usd, leg="txflow", sym="BTC", hour=None, t=0.0):
    r = {"kind": "funding", "t": t, "leg": leg, "sym": sym, "usd": usd}
    if hour is not None:
        r["hour"] = hour
    return r


# ---------------------------------------------------------------------------------------------- funding-1
def test_report_sums_legacy_funding_records_without_an_hour_as_before():
    """The legacy hourly path journals no `hour`: every such record is a payment and still counts."""
    recs = [_f(0.01, t=1.0), _f(0.01, t=2.0), _f(-0.004, leg="hedge", t=3.0)]
    assert analyse(recs)["funding_usd"] == pytest.approx(0.016)


def test_report_counts_each_leg_market_and_hour_once_keeping_the_last():
    recs = [_f(0.01, "txflow", "BTC", 3600, 1.0), _f(-0.004, "hedge", "BTC", 3600, 2.0),    # one hour, two legs
            _f(0.02, "txflow", "ETH", 3600, 3.0),                                            # another market
            _f(0.03, "txflow", "BTC", 7200, 4.0),                                            # another hour
            _f(0.011, "txflow", "BTC", 3600, 5.0),                                           # re-journalled: last kept
            _f(0.005, t=6.0)]                                                                # legacy: counted
    assert analyse(recs)["funding_usd"] == pytest.approx(0.011 - 0.004 + 0.02 + 0.03 + 0.005)


# ---------------------------------------------------------------------------------------------- funding-2
class _Fresh(dict):
    """A stats map whose entry is a NEW dict at every read, as when a market_stats message arrives between polls.
    The old dicts are kept alive so that id() cannot be reused."""

    def __init__(self, rate):
        super().__init__()
        self.rate, self.made = rate, []

    def get(self, key, default=None):
        d = {"current_funding_rate": self.rate}
        self.made.append(d)
        return d


async def _poll(tmp_path, monkeypatch, tx_stats, hl_stats, stale_s=0.05):
    from lbot import dn_app, txflow_marketdata

    class NoRest:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(txflow_marketdata, "TxRest", NoRest)
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    ctl, *_ = build_pair(tmp_path, Clock(float(HOUR0) + 60.0), cfg, carry=0.0)
    cfg["dn"]["funding"]["poll_s"] = 0.01
    cfg["dn"]["funding"]["stale_s"] = stale_s
    a = dn_app.DnApp.__new__(dn_app.DnApp)
    a.cfg, a.ctl = cfg, ctl
    a.primary, a.venue = "lighter", "lighter"
    a._stats_seen = {}
    a.fb = FundingBook(1.0, time.time)
    a.tx_feed, a.hl_feed = SimpleNamespace(stats=tx_stats), SimpleNamespace(stats=hl_stats)
    task = asyncio.create_task(a._poll_funding())
    await asyncio.sleep(0.4)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    now = time.time()
    return a, now - a.fb.rate[(TX, "BTC")][1], now - a.fb.rate[(HEDGE, "BTC")][1]


async def test_a_live_primary_stats_feed_stays_fresh(tmp_path, monkeypatch):
    """The guard must not make a primary that keeps sending market_stats look stale."""
    a, tx_age, hl_age = await _poll(tmp_path, monkeypatch, _Fresh("0.0012"), _Fresh("0.0008"))
    assert tx_age < 0.05 and hl_age < 0.05
    assert a.fb.rate[(TX, "BTC")][0] == pytest.approx(0.0012)
    assert a.fb.rate[(HEDGE, "BTC")][0] == pytest.approx(0.0008)


async def test_the_two_feeds_are_judged_apart(tmp_path, monkeypatch):
    """Keyed by (leg, market): a live hedge does not keep a frozen primary fresh, nor the other way round."""
    a, tx_age, hl_age = await _poll(tmp_path, monkeypatch, {"BTC": {"current_funding_rate": "0.0012"}},
                                    _Fresh("0.0008"))
    assert tx_age > 0.05 and hl_age < 0.05
    assert {(TX, "BTC"), (HEDGE, "BTC")} <= set(a._stats_seen)
    assert all(k[0] in (TX, HEDGE) for k in a._stats_seen)
    a, tx_age, hl_age = await _poll(tmp_path, monkeypatch, _Fresh("0.0012"),
                                    {"BTC": {"current_funding_rate": "0.0008"}})
    assert tx_age < 0.05 and hl_age > 0.05
