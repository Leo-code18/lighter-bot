"""Audit 12 Dec (b), area "clock": the weekly points epoch (Monday 00:00 UTC) and gaps in time.

Each test fails on HEAD (aa4a085 + notes) and passes on code that keeps every hour in the week it belongs to."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_gap)

from dn_fixtures import Clock, build_pair, tick_all                 # noqa: E402
from test_dn_gap import HOUR0, H, feed, gap_cfg, hold, records      # noqa: E402
from lbot.strategies.delta_neutral import epoch_start               # noqa: E402
from lbot.strategies.dn_report import analyse                       # noqa: E402

E = int(epoch_start(HOUR0) + 7 * 86400)    # a Monday 00:00 UTC (18 Jan 2027), 64 h after the test clock's hour
OLD = E - 7 * 86400                        # the epoch that ends at E


def _old_week(ctl):
    """Every record the controller keeps of the epoch that ended at E: archived ledgers and journalled ones."""
    return [L for L in ctl.ledgers if L["epoch"] == OLD] + [r for r in records(ctl, "epoch") if r["epoch"] == OLD]


async def test_clock_1_hours_slept_through_before_monday_are_counted_in_the_week_they_belong_to(tmp_path):
    """The laptop sleeps from Sunday 21:01 to Monday 01:10 UTC with the pair held. The paper bot books the four
    hours it slept through once it wakes (their settled records are read then). Two of them (paid at 22:00 and
    23:00 Sunday) were paid, and held, in the OLD week; they belong to its ledger (funding, boosted hours, the
    weekly cost budget). HEAD rolls the epoch first and books all four into the NEW week."""
    clock = Clock(float(E - 3 * H + 60))
    cfg = gap_cfg(tmp_path, window_h=0)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    assert ctl.ledger.epoch == OLD
    clock.advance(4 * H + 540.0)                                           # asleep until Monday 01:10
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    hours = [E + k * 3600 for k in (-2, -1, 0, 1)]
    assert sorted(ctl._fund_pending) == hours
    feed(ctl, "BTC", {h: (0.0010, 0.0004) for h in hours}, px=79000.0)
    await tick_all(ctl)
    assert len(records(ctl, "gap")) == 4                                   # all four hours were scored once
    old = _old_week(ctl)
    assert old, "the old week was never archived"
    # the hours paid on Sunday 22:00 and 23:00 are the old week's: at least those two belong to it
    assert max(L["boosted_h"] for L in old) >= 2, (
        f"old week boosted_h={[L['boosted_h'] for L in old]}, new week boosted_h={ctl.ledger.boosted_h}")
    assert max(abs(L["funding_tx"]) for L in old) > 0


async def test_clock_2_a_restart_over_monday_keeps_the_old_weeks_ledger(tmp_path):
    """A paper bot (paper.resume) is stopped on Sunday 23:50 and started again on Monday 00:10. Its saved ledger
    is the old week's: HEAD's _load_state drops it without a trace (not archived in ctl.ledgers, no `epoch`
    journal record), so whatever the old week gathered since the last 5-minute `ledger` record is lost, and the
    hour it held on Sunday 23:00-24:00 is booked into the new week."""
    clock = Clock(float(E - 600))
    cfg = gap_cfg(tmp_path, window_h=0)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)                                                    # writes a `ledger` record now
    ctl.ledger.tx_volume += 1234.0                                         # what the old week gathered since
    ctl.ledger.boosted_h += 3.0
    ctl.save_state()
    clock.advance(1200.0)                                                  # restarted Monday 00:10
    back, txf2, hlf2, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert back.resumed and back.ledger.epoch == E
    await tick_all(back)
    old = _old_week(back)
    assert old and any(L["tx_volume"] >= 1234.0 and L["boosted_h"] >= 3.0 for L in old), (
        "the saved old-week ledger was dropped at the restart")


async def test_clock_3_a_clock_stepped_back_over_monday_does_not_reset_the_old_weeks_ledger(tmp_path):
    """The laptop's clock is ~1.1 s behind the venue; a time sync steps it. Ticks at Monday 00:00:00.5, then (the
    sync steps it back) 23:59:59.4 Sunday, then 00:00:01. HEAD's _roll_epoch (`!=`) archives the old week, starts
    an EMPTY ledger for the old week, then archives that empty one too: the old week appears twice, the last
    record of it being empty (and its weekly cost budget starts again from zero)."""
    clock = Clock(float(E - 30))
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    await tick_all(ctl)
    ctl.ledger.tx_volume = 1000.0
    for t in (E + 0.5, E - 0.6, E + 1.0):
        clock.t = t
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
    eps = [L["epoch"] for L in ctl.ledgers]
    assert len(eps) == len(set(eps)), f"archived epochs {eps}"
    last_old = [r for r in records(ctl, "epoch") if r["epoch"] == OLD][-1]
    assert last_old["tx_volume"] == 1000.0


@pytest.mark.xfail(strict=False, reason="open: clock-4, not in this lane")
def test_clock_4_the_report_shows_the_newest_ledger_not_the_last_finished_week():
    """`python -m lbot.dn report` prints legging_cost, avg_oi_usd and cost_usd from `last_ledger`. HEAD takes
    (all `ledger` records) + (all `epoch` records) and the last of that list: once one week has ended, the report
    shows that finished week's numbers forever, not the current ledger."""
    recs = [
        {"kind": "ledger", "t": OLD + 3600.0, "epoch": OLD, "cost_usd": 1.0},
        {"kind": "epoch", "t": E + 1.0, "epoch": OLD, "cost_usd": 9.0},
        {"kind": "ledger", "t": E + 300.0, "epoch": E, "cost_usd": 0.5},
        {"kind": "ledger", "t": E + 86400.0, "epoch": E, "cost_usd": 4.0},
    ]
    last = analyse(recs)["last_ledger"]
    assert last["epoch"] == E and last["cost_usd"] == 4.0, f"report shows {last}"
