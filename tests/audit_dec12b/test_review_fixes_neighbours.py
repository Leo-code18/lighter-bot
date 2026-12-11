"""12 Dec audit 2, review of the fixes (reviewer D): clock-5's carried halt flattens as a same-day halt does, and
_unwind tests the venue's minimum at the order's own price without venue_takes' 1% slack. The neighbouring cases that
must keep working are here too."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/
sys.path.insert(0, str(Path(__file__).resolve().parent))          # this folder

from dn_fixtures import HL_SPECS, Clock, build_pair, tick_all       # noqa: E402
from test_dn_gap import gap_cfg                                     # noqa: E402
from test_dn_pair_step import one_market                            # noqa: E402
from test_state_clock_neighbours import MIDNIGHT, _state            # noqa: E402
from lbot.markets import MarketSpec                                 # noqa: E402
from lbot.orders import Fill, Place                                 # noqa: E402


# ------------------------------------------------------------------ clock-5: the carried halt
async def _carried(tmp_path, prep=None):
    """A loss 1.5x the limit seen at 23:59:45 that stays: confirmed 20 s later, after 00:00 UTC."""
    clock = Clock(float(MIDNIGHT - 20))
    cfg = gap_cfg(tmp_path, window_h=0)
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    ctl.d["loss_confirm_s"] = 20.0
    if prep is not None:
        prep(ctl)
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    eq = [1000.0]
    ctl.trusted_equity = lambda: eq[0]
    await tick_all(ctl)
    eq[0] = 1000.0 - 1.5 * limit
    for t in range(MIDNIGHT - 15, MIDNIGHT + 31, 5):
        clock.t = float(t)
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
    return ctl, clock, cfg


async def test_clock5_review_the_carried_halt_flattens_and_the_new_day_halt_stays_clear(tmp_path):
    ctl, clock, cfg = await _carried(tmp_path)
    pr = ctl.pair_risk
    assert ctl.exit_all and pr.flatten and "the day before" in pr.paused
    assert pr.loss_halt is None                         # the old day's halt is not carried into the new day
    assert ctl.flattening                                # _trade runs _flatten_step (reduce-only IOCs)
    st = _state(ctl)
    assert st["exit_all"] is True and st["flatten"] is True and st["paused"] == pr.paused


async def test_clock5_review_the_flatten_survives_a_restart_and_resume_clears_it(tmp_path):
    ctl, clock, cfg = await _carried(tmp_path)
    back, *_ = build_pair(tmp_path, Clock(clock() + 60.0), cfg, carry=0.0)
    assert back.pair_risk.flatten and back.flattening and back.exit_all
    back.resume()
    assert back.pair_risk.paused is None and not back.pair_risk.flatten and not back.exit_all
    again, *_ = build_pair(tmp_path, Clock(clock() + 120.0), cfg, carry=0.0)
    assert again.pair_risk.paused is None and not again.flattening and not again.exit_all


async def test_clock5_review_with_flatten_on_loss_halt_off_it_only_exits(tmp_path):
    """Off: a same-day halt holds until 00:00 UTC and then exits through exit_all; after midnight that is exit_all
    alone, as before this change. No pause, no flatten."""
    def off(ctl):
        ctl.cfg["risk"]["flatten_on_loss_halt"] = False
    ctl, clock, cfg = await _carried(tmp_path, off)
    assert ctl.exit_all and ctl.pair_risk.paused is None and not ctl.pair_risk.flatten and not ctl.flattening


async def test_clock5_review_an_existing_kill_pause_keeps_its_text_and_flattens(tmp_path):
    def kill(ctl):
        ctl.pair_risk.paused = "killed from console"
    ctl, clock, cfg = await _carried(tmp_path, kill)
    assert ctl.pair_risk.paused == "killed from console" and ctl.pair_risk.flatten and ctl.exit_all


# ------------------------------------------------------------------ exits-1: the minimum at the order's price
# The reviewer's probe holds 0.000126 BTC on a 5-decimal spec: not a size that venue can hold or trade (its step is
# 0.00001), so _unwind floors it to 0.00012 = $9.60, which the venue refuses. Here the spec has 6 decimals, so the
# $10.00-10.10 band the review is about holds real, tradable sizes.
FINE = dict(HL_SPECS, BTC=MarketSpec("BTC", 0, 1, 6, 0.00001, 10.0))


def _spy(ctl):
    sent = []
    real = ctl.send

    async def send(leg, ops, *a, **kw):
        sent.extend((leg.name, op) for op in ops)
        return await real(leg, ops, *a, **kw)
    ctl.send = send
    return sent


@pytest.mark.parametrize("pos, sent_size", [
    (0.000126, 0.000126),       # $10.08 at the sell's limit (14 bps under the mid): the venue takes it
    (-0.000126, 0.000126),      # a buy, valued higher at its limit: taken
    (0.000125, None),           # $9.997 at the sell's limit: under $10, the venue refuses it: dust, nothing sent
    (-0.000124, None),          # $9.945 at the buy's limit: dust
    (0.0002, 0.0002),           # well above the minimum: closed whole, as before
])
async def test_exits1_review_unwind_where_min_quote_binds(tmp_path, pos, sent_size):
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=FINE)
    ctl._plan = lambda now: None
    hl_ex.book.apply(Fill("BTC", pos < 0, 80090.0, abs(pos), 0.0, 901))
    sent = _spy(ctl)
    await ctl._unwind(ctl.hl, "BTC", abs(pos), why="test")
    places = [op for name, op in sent if name == ctl.hl.name and isinstance(op, Place)]
    if sent_size is None:
        assert not places
    else:
        assert len(places) == 1 and places[0].size == pytest.approx(sent_size) and places[0].reduce_only
        assert places[0].is_ask == (pos > 0)
        assert (ctl.hl.name, "BTC") in ctl.unwind_cid            # the gate and the paper venue accepted it
