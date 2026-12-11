"""Audit dec12b, area "exits": an outage flatten across a restart."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_pair_step)

from dn_fixtures import Clock, build_pair, step                     # noqa: E402
from test_dn_pair_step import one_market                             # noqa: E402
from lbot.orders import Fill                                        # noqa: E402


def held(tx_ex, hl_ex, clock, tx_units, hl_units):
    t = clock()
    if tx_units:
        tx_ex.book.apply(Fill("BTC", tx_units < 0, 80000.0, abs(tx_units), t, 901))
    if hl_units:
        hl_ex.book.apply(Fill("BTC", hl_units < 0, 80090.0, abs(hl_units), t, 902))


async def test_exits4_an_outage_flatten_is_not_carried_across_a_restart(tmp_path):
    """The primary venue is down past outage.flatten_after_min: the outage guard sets urgent_flatten, pauses, and the
    hedge leg is flattened; its log says the primary leg, when it returns, is closed while the bot stays paused.
    The bot restarts (a crash, a quiet-log kill) and the primary venue is back. urgent_flatten is not saved, and the
    outage pause is saved without its flatten flag, so after the restart nothing flattens: the hedger instead OPENS
    a new hedge short on the venue the flatten had just closed, and the pair is rebuilt while the bot is paused."""
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, 0.01, -0.01)
    lim = cfg["dn"]["outage"]["flatten_after_min"] * 60.0
    assert lim > 0
    ctl.tx.down_since = clock() - lim - 1.0                    # the primary venue is down past the limit
    ctl._outage_guard(clock())
    assert ctl.urgent_flatten and ctl.pair_risk.paused, "setup: the outage flatten started"
    ctl.save_state()

    # restart: same state file, the venues' positions as the flatten left them (the hedge leg closed), primary back
    clock2 = Clock(clock() + 60.0)
    ctl2, txf2, hlf2, tx_ex2, hl_ex2 = build_pair(tmp_path, clock2, cfg)
    ctl2._plan = lambda now: None
    held(tx_ex2, hl_ex2, clock2, 0.01, 0.0)
    assert ctl2.pair_risk.paused, "setup: the outage pause survived the restart"
    await step(ctl2, clock2, txf2, hlf2, n=20)
    assert hl_ex2.pos_units("BTC") == pytest.approx(0.0, abs=1e-12), \
        f"after the restart the hedge leg the outage flatten closed was re-opened: {hl_ex2.pos_units('BTC'):+.5f}"
    assert tx_ex2.pos_units("BTC") == pytest.approx(0.0, abs=1e-12), "the returned primary leg was not flattened"


async def test_exits4_control_without_a_restart_the_returned_primary_is_flattened(tmp_path):
    """Control (passes on HEAD): the same flatten in one process closes the returned primary leg and opens nothing."""
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, 0.01, 0.0)                       # the hedge leg already flattened
    ctl.tx.down_since = clock() - cfg["dn"]["outage"]["flatten_after_min"] * 60.0 - 1.0
    ctl._outage_guard(clock())
    await ctl._trade(clock())                                  # the main loop that raised it starts the flatten
    assert ctl.flattening
    ctl.tx.down_since = None                                   # the primary venue is back
    await step(ctl, clock, txf, hlf, n=20)
    assert hl_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12)
