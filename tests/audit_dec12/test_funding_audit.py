"""Audit dec12, area `funding`: settled funding, the hourly boost counters, the report's hour table, the poller.

Each test asserts the CORRECT behaviour and fails on the code as audited.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))     # tests/: dn_fixtures, test_dn_gap helpers

from dn_fixtures import Clock, build_pair, tick_all          # noqa: E402
from test_dn_gap import H, HOUR0, feed, gap_cfg, hold          # noqa: E402

from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook   # noqa: E402
from lbot.strategies.dn_report import analyse                  # noqa: E402


def all_records(ctl) -> list[dict]:
    out = []
    for f in sorted(ctl.journal.folder.glob("dn-*.jsonl")):
        out += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
    return out


async def test_funding_AUD_report_counts_a_rejournalled_funding_hour_once(tmp_path):
    """LOW. dn_report.analyse sums EVERY `funding` journal record (dn_report.py:133), while boost_hours right above
    it de-duplicates `gap` records per (sym, hour) because "a market-hour journalled twice (a restart)" happens
    (dn_report.py:62). The same restart re-journals that hour's two `funding` records: paper.resume saves the state
    up to 2 s after a booking (delta_neutral.py:1784), so a bot killed in that window comes back with the hour still
    in `fund_pending` and books it again. The ledger is right (it was rolled back with the state), but the report's
    `funding_usd` counts the hour twice: the run summary overstates (or understates) funding cash.
    Fix: in analyse, key settled funding records by (leg, sym, hour) and keep the last, as boost_hours does."""
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, window_h=0)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    clock.advance(H)
    for f in (txf, hlf):
        f.touch()
    await tick_all(ctl)                                   # the hour is noted
    nxt = HOUR0 + 3600
    assert nxt in ctl._fund_pending
    ctl.save_state()                                      # last save before the booking
    feed(ctl, "BTC", {nxt: (0.0010, 0.0004)})
    await tick_all(ctl)                                   # booked and journalled ... and the process dies (< 2 s)
    assert len([r for r in all_records(ctl) if r.get("kind") == "funding"]) == 2
    clock.advance(1.0)
    back, txf2, hlf2, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)     # restart: paper.resume
    assert back.resumed and nxt in back._fund_pending
    feed(back, "BTC", {nxt: (0.0010, 0.0004)})
    for f in (txf2, hlf2):
        f.touch()
    await tick_all(back)
    ledger_cash = back.ledger.funding_tx + back.ledger.funding_hl
    pay = 0.015 * 80000.0 * (0.0010 - 0.0004) / 100.0
    assert ledger_cash == pytest.approx(pay)              # the ledger counts the hour once
    rep = analyse(all_records(back))
    assert rep["boost"]["hours"] == 1                     # the hour table de-duplicates the gap record ...
    assert rep["funding_usd"] == pytest.approx(ledger_cash), \
        f"report funding {rep['funding_usd']:.6f} vs ledger {ledger_cash:.6f}: the re-journalled hour counted twice"


async def test_funding_AUD_primary_lighter_stats_frozen_are_not_restamped_fresh(tmp_path, monkeypatch):
    """LOW. dn_app._poll_funding, Lighter primary (the running Robinhood Chain + Core pairs): the primary's
    `current_funding_rate` is copied from tx_feed.stats into the FundingBook on every poll with a NEW timestamp
    (dn_app.py:545-549), even when the feed has not delivered a market_stats message for a long time. The hedge
    side has the audit-5 L7 guard right below (dn_app.py:559-567: a stats dict that stays the same object is stale
    and is not re-stamped), the primary side has none. A primary stats stream that went quiet therefore never trips
    funding-stale: the carry EMA keeps stepping on a frozen primary rate, and the fallback booking (no settled
    record after settle_wait_s) books that frozen rate as if fresh.
    Fix: apply the same id()-based staleness check to the primary's stats (key it by venue and market)."""
    from lbot import dn_app, txflow_marketdata

    class NoRest:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(txflow_marketdata, "TxRest", NoRest)
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    stale_s = 0.05
    cfg["dn"]["funding"]["poll_s"] = 0.01
    cfg["dn"]["funding"]["stale_s"] = stale_s
    a = dn_app.DnApp.__new__(dn_app.DnApp)
    a.cfg, a.ctl = cfg, ctl
    a.primary, a.venue = "lighter", "lighter"
    a._stats_seen = {}
    a.fb = FundingBook(1.0, time.time)
    # one market_stats message each, then nothing more from either feed: the same dict objects stay in place
    a.tx_feed = SimpleNamespace(stats={"BTC": {"current_funding_rate": "0.0012"}})
    a.hl_feed = SimpleNamespace(stats={"BTC": {"current_funding_rate": "0.0008"}})
    task = asyncio.create_task(a._poll_funding())
    await asyncio.sleep(0.4)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    now = time.time()
    hedge_age = now - a.fb.rate[(HEDGE, "BTC")][1]
    primary_age = now - a.fb.rate[(TX, "BTC")][1]
    assert hedge_age > stale_s                           # the hedge's frozen stats age (audit 5, L7) ...
    assert primary_age > stale_s, \
        f"primary rate re-stamped fresh ({primary_age:.3f} s old) although its stats never changed"
