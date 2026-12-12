"""Audit 13 Dec, angle "acct" (money conservation): the layer under the printed numbers.

Each test fails on a18f9e0 and passes once the money it follows is booked where it belongs."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures)

from dn_fixtures import LIGHTER_SPECS, Clock, FakeFeed, build_pair, make_cfg, tick_all   # noqa: E402
from lbot.dn_app import DnPaperExchange                              # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, Leg             # noqa: E402

H = 3600.0
HOUR0 = 1_800_000_000 // 3600 * 3600


def _hold(tx_ex, hl_ex, sym, units, px=80000.0):
    for ex, u in ((tx_ex, units), (hl_ex, -units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}}})


async def _legacy_pair(tmp_path, clock):
    """A paper pair on the polled-rate funding path (dn.funding.settled off, no hourly rule: every pair that is
    not two Lighter exchanges, and config.dn-smoke.yaml / config.dn-lighter-hedge-before-hourly.yaml), with
    paper.resume on. Paused, so that nothing trades: only the clock and the funding move."""
    cfg = make_cfg(tmp_path)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    assert not ctl.settle_on and not ctl.fund_settled
    ctl.pair_risk.paused = "audit: hold still"
    _hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    return ctl, txf, hlf, cfg


async def test_acct_1_legacy_funding_an_hour_that_passes_during_a_resumed_restart_is_never_paid(tmp_path):
    """The pair holds BTC short 0.015 / long 0.015 on the polled-rate funding path with paper.resume. The bot is
    restarted at 10:59:30 and is back at 11:00:30 (the 75-90 s restarts of 12 Dec). Running straight through, the
    change of hour books one funding payment per leg (_accrue -> _book_funding). After the restart nothing is
    booked: `_funding_hour` is saved and restored only when settle_on (save_state, _restore_funding), so the new
    process starts its hour count at 11 and the 11:00 payment, which the positions held, is lost from both paper
    accounts for good. Longer downtimes lose every hour they span (the settled path books up to 240 of them)."""
    # reference: no restart
    ref_clock = Clock(float(HOUR0 + H - 30))
    ref, rtxf, rhlf, _ = await _legacy_pair(tmp_path / "ref", ref_clock)
    ref_clock.advance(60.0)
    rtxf.touch()
    rhlf.touch()
    await tick_all(ref)
    assert ref.tx.funding_paid != 0.0 and ref.hl.funding_paid != 0.0       # the 11:00 hour, booked once
    # the same hour with a restart across it
    clock = Clock(float(HOUR0 + H - 30))
    ctl, txf, hlf, cfg = await _legacy_pair(tmp_path / "run", clock)
    ctl.save_state()                                                       # the clean shutdown's last save
    clock.advance(60.0)
    back, *_ = build_pair(tmp_path / "run", clock, cfg)
    assert back.resumed and back.tx.exchange.pos_units("BTC") == pytest.approx(-0.015)
    await tick_all(back)
    assert (back.tx.funding_paid, back.hl.funding_paid) == pytest.approx((ref.tx.funding_paid, ref.hl.funding_paid)), (
        "the funding hour that passed while the paper bot was down was never booked")


async def test_acct_3_legacy_funding_hours_slept_through_are_paid_once_not_once_each(tmp_path):
    """The same polled-rate pair, no restart: the laptop sleeps from 10:59:30 to 15:00:30 with the pair held (the
    paper run goes on after a sleep: tick()'s `frozen` branch). Four changes of hour passed (11, 12, 13, 14 and 15
    makes five). On the venue each leg pays (or gets) funding every hour it holds the position; the settled path
    books each slept hour (_funding_due: "a paper account's positions stood still meanwhile, so each gets them").
    The polled-rate path calls _book_funding() once for the whole jump (_accrue: `hour > _funding_hour`), so the
    paper accounts are charged one hour of five."""
    ref_clock = Clock(float(HOUR0 + H - 30))
    ref, rtxf, rhlf, _ = await _legacy_pair(tmp_path / "ref", ref_clock)
    ref_clock.advance(60.0)
    rtxf.touch()
    rhlf.touch()
    await tick_all(ref)
    one = (ref.tx.funding_paid, ref.hl.funding_paid)                        # one hour, both legs
    assert one[0] != 0.0
    clock = Clock(float(HOUR0 + H - 30))
    ctl, txf, hlf, _ = await _legacy_pair(tmp_path / "run", clock)
    clock.advance(4 * H + 60.0)                                            # asleep until 15:00:30
    txf.touch()
    hlf.touch()
    # the funding poller has run since the wake (rates as fresh as in the reference); without this the jump is not
    # booked at all: the rates polled before the sleep are older than funding.stale_s ("funding-skip")
    ctl.fb.update(TX, "BTC", -0.001)
    ctl.fb.update(HEDGE, "BTC", 0.001)
    for _ in range(3):                                                     # the frozen tick, then normal ticks
        await tick_all(ctl)
        clock.advance(1.0)
        txf.touch()
        hlf.touch()
    assert (ctl.tx.funding_paid, ctl.hl.funding_paid) == pytest.approx((5 * one[0], 5 * one[1]), rel=0.01), (
        f"five hours held, booked {ctl.tx.funding_paid / one[0]:.1f} of them")


def test_acct_2_paper_liquidation_distance_leaves_out_the_funding_the_leg_paid():
    """A paper leg's funding cash lives in Leg.funding_paid (_book_leg / _book_funding), never in the paper
    exchange. Leg.equity() adds it; DnPaperExchange.liq_distance_pct (and PaperExchange's) computes equity as
    capital + trading P&L only. On a venue funding is settled into the collateral, so the distance it reports
    falls as the leg pays. In paper a leg that has paid funding shows a liquidation distance that is too far:
    the delever guard (_delever_guard, _trim_factor), the gate's liq check (dn_risk) and proj_liq_pct read it, so
    paper trims later than the venue would, and the paper run under-states how close a leg came (worst_liq_*).
    Here: $250 hedge leg, short 0.15 BTC at 80,000 ($12,000, 48x for a sharp number), $30 of funding paid."""
    clock = Clock(float(HOUR0))
    feed = FakeFeed(LIGHTER_SPECS, clock)
    feed.set("BTC", 80000.0, 80000.2)
    ex = DnPaperExchange(feed, LIGHTER_SPECS, 250.0, 0.3, 0.3, 0.0, clock=clock, mmr_by_sym={"BTC": 0.012})
    ex.restore({"capital": 250.0, "pos": {"BTC": {"size": -0.15, "avg_px": 80000.1, "n_fills": 1}}})
    leg = Leg(HEDGE, ex, feed, LIGHTER_SPECS, risk=None, paper=True, venue="lighter", funding_paid=-30.0)
    notional = 0.15 * feed.books["BTC"].mid
    venue_like = (leg.equity() - 0.012 * notional) / notional * 100.0      # what the venue's own margin says
    got = leg.exchange.liq_distance_pct("BTC")
    assert got == pytest.approx(venue_like, abs=0.01), (
        f"paper liq distance {got:.3f}% vs {venue_like:.3f}% on the leg's equity with its funding paid")
