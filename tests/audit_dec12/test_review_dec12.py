"""Independent review of the 12 Dec hot fix (hedge-1/2/3, risk-1/2). Each test asserts what the fix should give on a
real exchange; a failing test here is review evidence, not a broken fixture."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_pair_step)

from dn_fixtures import Clock, build_pair, make_cfg, sell_through, step   # noqa: E402
from test_dn_pair_step import COARSE, on_grid, one_market          # noqa: E402
from lbot.orders import Cancel                                     # noqa: E402
from lbot.strategies import dn_config as dncfg                     # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan               # noqa: E402


@pytest.fixture
def clock():
    return Clock()


def spy(ctl):
    sent = []
    real = ctl.send

    async def send(leg, ops, *a, **kw):
        sent.extend((leg.name, op) for op in ops)
        return await real(leg, ops, *a, **kw)
    ctl.send = send
    return sent


def resting(ctl, tx_ex):
    o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
    return o if o is not None and o.status == "open" else None


async def _entry_down_to_a_small_remainder(tmp_path, clock, part=0.0047):
    """An entry of 0.035 BTC (pair grid 0.001) filled by public sells of `part`: stop when the open remainder of the
    resting bid is under the minimum order (the hedge-1 situation) and is the order that lands it on the grid."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    ctl._plan = lambda now: None
    ctl.plans["BTC"] = MarketPlan(1, 0.035 * 80000.0, 0.035, clock() - 1e6)
    mn = max(ctl.min_usd(ctl.tx, "BTC"), ctl.min_usd(ctl.hl, "BTC"))
    for _ in range(300):
        await step(ctl, clock, txf, hlf, n=2)
        o = resting(ctl, tx_ex)
        if o is None:
            continue
        held = tx_ex.pos_units("BTC")
        if o.size * 80000.0 < mn and not on_grid(held) and on_grid(held + o.size):
            return ctl, txf, hlf, tx_ex, hl_ex, o
        sell_through(txf, "BTC", o.price - 1.0, size=part)
    raise AssertionError("setup: no small grid-landing remainder came to rest")


async def test_review_hedge_1_a_kept_entry_remainder_survives_a_move_of_the_touch(tmp_path, clock):
    """hedge-1 is claimed fixed: the partly filled entry order that lands the primary on the pair grid is kept. But
    when the touch moves (reprice_ticks 2, min_rest_s 3 s: seconds on any live book) the reprice block's "a modify
    could fill twice" rule cancels it (open + new = 2 x remainder > remainder), and rule 1 forbids re-placing it.
    The primary then stays off the grid for good, exactly as in the audit's finding."""
    ctl, txf, hlf, tx_ex, hl_ex, o = await _entry_down_to_a_small_remainder(tmp_path, clock)
    sent = spy(ctl)
    txf.set("BTC", 80010.0, 80010.1)                 # the touch moves on both venues (the basis is unchanged)
    hlf.set("BTC", 80100.0, 80101.0)
    await step(ctl, clock, txf, hlf, n=10)           # 5 s, no trade: past min_rest_s, the reprice is due
    for _ in range(30):
        await step(ctl, clock, txf, hlf)
        r = resting(ctl, tx_ex)
        if r is not None:
            sell_through(txf, "BTC", r.price - 1.0)  # whatever rests now fills whole
    await step(ctl, clock, txf, hlf, n=8)
    held, hedge = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    cancelled = any(isinstance(op, Cancel) and op.cid == o.cid for _, op in sent)
    assert on_grid(held), (f"primary {held:.6f} BTC is off the pair grid (hedge {hedge:+.6f}); the kept remainder "
                           f"{o.size:.6f} was {'cancelled by the reprice' if cancelled else 'lost'} and never re-placed")


@pytest.mark.xfail(strict=True, reason="needs open finding hedge-4: the one-step net (0.001 BTC = $80) is under the "
                                       "hedge's 5%-padded minimum ($84); with the padding removed this test passes")
async def test_review_hedge_1_the_audit_scenario_ends_with_the_hedge_matching_the_primary(tmp_path, clock):
    """The audit's own hedge-1 run (public sells of 0.0047 BTC). test_hedge_1 passes through its first disjunct only:
    the primary lands on the grid (0.035), but the hedge stays at -0.034. The one-step net (0.001 BTC, $80) is under
    the hedge's padded minimum (open finding hedge-4) and _hedge's rule 4 never grows a hedge, so the pair is now MORE
    naked than before the fix ($80 against $56) and still not hedged "the same or larger"."""
    from test_hedge_audit import _enter_with_partial_fills
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    await _enter_with_partial_fills(ctl, clock, txf, hlf, tx_ex, part=0.0047)
    held, hedge = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert abs(hedge) >= held - 1e-9, (f"primary {held:.6f}, hedge {hedge:+.6f}: under-hedged by "
                                       f"{held - abs(hedge):.6f} BTC (${ctl.naked_usd('BTC'):.0f} naked)")


# ---------------------------------------------------------------------------------------------- the deleverage guard

def _two_market_delever(tmp_path, pos, plans):
    clock = Clock()
    cfg = make_cfg(tmp_path, alloc={"mode": "equal", "max_weight": 1.0})
    cfg["markets"] = ["BTC", "ETH"]
    dncfg.validate_dn(cfg)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    tx_ex.pos_units = lambda s: pos.get(s, 0.0)
    hl_ex.pos_units = lambda s: -pos.get(s, 0.0)
    tx_ex.liq_distance_pct = lambda s: 0.9 * ctl.threshold_pct(s) if pos.get(s) else None    # under T, not urgent
    hl_ex.liq_distance_pct = lambda s: None
    ctl._trim_factor = lambda: 0.95                  # a mild breach: the factor sits at its 0.95 cap
    for s, p in plans.items():
        ctl.plans[s] = p
    ctl.delever, ctl._delever_at, ctl._delever_last_ratio = None, -1e18, 1e9   # the guard starts the trim itself
    return ctl, clock


@pytest.mark.parametrize("btc_plan", [MarketPlan(1, 3200.0, 0.04, 1.0),        # control: a BTC cut under way
                                      MarketPlan(-1, 4800.0, -0.06, 1.0)])     # BTC turning to the other side
def test_review_risk_1_a_turning_market_does_not_ratchet_another_markets_trim(tmp_path, btc_plan):
    """_apply_trim now leaves a turning plan alone, but _delever_guard's "deeper" test still counts it: a turn whose
    plan is bigger than |position| x r2 / 0.95 reads "deeper" on every tick, so every tick _apply_trim(r2) runs again
    and cuts every OTHER market by r2 (or one minimum order) each time its position has caught up with its plan. Before
    the fix the turn was rewritten once and the other markets were cut once. ETH here is at its plan and needs no
    deeper cut at r2 = 0.95 (|u| x 0.95 < |plan| x 0.95 is false)."""
    pos = {"BTC": 0.05, "ETH": 1.0}
    ctl, clock = _two_market_delever(tmp_path, pos, {"BTC": btc_plan, "ETH": MarketPlan(1, 2400.0, 1.0, 1.0)})
    for _ in range(10):                              # ten guard ticks; ETH's maker exits carry out each cut
        clock.advance(1.0)
        ctl._delever_guard(clock())
        assert ctl.delever is not None
        pos["ETH"] = ctl.plans["ETH"].units
    assert ctl.plans["ETH"].units >= 0.95 - 1e-9, (
        f"ETH was cut to {ctl.plans['ETH'].units:.4f} (from 1.0) in ten ticks: ratcheted by a turn in another market")
