"""13 Dec audit c, angle "live2", question (c): three controller rules from tonight's fixes that no test pinned (the
trim-wait pop of O4, the cap on owed funding hours of acct-3, the epoch filter of crash-4's closed-week restore).
Each test PASSES on the current code and fails under the one-line mutation named in its docstring.

Paper exchanges and the fixtures' fake clock; nothing is started, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec13"))

from dn_fixtures import Clock, build_pair, make_cfg, tick_all            # noqa: E402
from lbot.strategies.delta_neutral import FUNDING_BACK_H, TX, epoch_start   # noqa: E402
from test_durability_fixes import advance, hold                         # noqa: E402
from test_dn_pair_step import COARSE, one_market                        # noqa: E402

H = 3600.0
HOUR0 = 1_800_000_000 // 3600 * 3600


async def test_live2_c4_a_blocked_tick_forgets_the_trim_back_off(tmp_path):
    """Mutation: the `self._trim_wait.pop(s, None)` of the blocked branch in _trim_off_grid deleted (13 Dec, O4: "Such
    a wait counts no try: the trim runs on the first tick after the rate halt or the outage ends"). The off-grid
    remainder (0.0003 BTC over a hedge step of 0.001) had backed off to 30 s; a rate halt then blocks one tick; the
    first tick after it must trim at once, not wait out the old back-off."""
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg, hedge_specs=COARSE)
    hold(tx, hl, 0.0013, hedge_units=-0.001)
    txf.touch()
    hlf.touch()
    sent = []

    async def unwind(leg, sym, size, why=None):
        sent.append((leg.name, sym, round(size, 6)))
    ctl._unwind = unwind
    ctl._trim_wait["BTC"] = (0.0013, 4, clock() + 30.0)      # four tries at this position: the next in 30 s
    await ctl._trim_off_grid()
    assert sent == []                                         # (the back-off holds while nothing blocks)
    ctl.tx.risk.rate_halt = "rate limit: test"
    await ctl._trim_off_grid()                                # blocked: no try, and the back-off is forgotten
    assert sent == []
    ctl.tx.risk.rate_halt = None
    clock.advance(1.0)
    txf.touch()
    hlf.touch()
    await ctl._trim_off_grid()
    assert sent == [(TX, "BTC", 0.0003)], f"the first tick after the halt waited out the old back-off: {sent}"


async def test_live2_c5_hours_owed_after_a_long_stop_are_capped_at_funding_back_h(tmp_path):
    """Mutation: `min(n + hours, FUNDING_BACK_H)` -> `n + hours` in _book_funding (acct-3). A resumed paper leg that
    held its position through a stop of FUNDING_BACK_H + 30 hours is owed FUNDING_BACK_H hours at most (an old file
    books no ancient hours), as the noted-hour path drops hours older than that."""
    clock = Clock(float(HOUR0 + H - 30))
    cfg = make_cfg(tmp_path)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    assert not ctl.settle_on and not ctl.fund_settled
    ctl.pair_risk.paused = "test: hold still"
    hold(tx_ex, hl_ex, -0.015)
    await tick_all(ctl)
    await advance(ctl, clock, txf, hlf, (FUNDING_BACK_H + 30) * H)    # the rates are stale on waking: kept owed
    assert ctl._fund_owed[(TX, "BTC")][0] == FUNDING_BACK_H, ctl._fund_owed


def test_live2_c6_the_closed_week_restore_takes_only_older_weeks_a_noted_hour_belongs_to(tmp_path):
    """Mutations of _restore_closed's filter: `e not in wanted or` dropped (closed_wanted), `not e < self.ledger.epoch
    or` dropped (closed_epoch), `or e in self._closed` dropped. Saved "closed" weeks: last week (the noted Monday
    00:00 hour belongs to it), the week before (no noted hour), and this week (a noted hour of this week belongs to it,
    but it is not an ended week). Only last week comes back, once, however often the restore runs."""
    monday = epoch_start(1_800_000_000) + 7 * 86400
    clock = Clock(monday + 300.0)
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    assert ctl.ledger.epoch == monday
    last, before = monday - 7 * 86400, monday - 14 * 86400
    ctl._fund_pending = {int(monday): {}, int(monday + 5 * H): {}}   # epoch_start(ts - 1): last week, this week
    n0 = len(ctl.ledgers)
    cl = {str(last): {"tx_fees": 0.5}, str(before): {"tx_fees": 0.7}, str(float(monday)): {"tx_fees": 0.9}}
    ctl._restore_closed(cl)
    assert sorted(ctl._closed) == [last], sorted(ctl._closed)
    assert ctl._closed[last].tx_fees == pytest.approx(0.5)
    ctl._restore_closed(cl)                                   # (a second restore adds nothing)
    assert len(ctl.ledgers) == n0 + 1, ctl.ledgers[n0:]
