"""The 'profitable or least downside' redesign (25 Oct): carry first, maker-first hedges with a capped taker
fallback, the weekly net-cost budget, collateral split, and the weekly scorecard fields. Plus audit 3's fixes."""
import asyncio
import json
import math

import pytest

from lbot.orders import Cancel, CancelAll, LiveOrder, Place, _mint
from lbot.strategies.delta_neutral import HEDGE, TX, PairController, epoch_start
from lbot.strategies.dn_tuning import Sample, Tuner
from dn_fixtures import Clock, build_pair, buy_through, make_cfg, sell_through, step, tick_all
from test_dn_pair import open_btc


@pytest.fixture
def clock():
    return Clock()


def default_pair(tmp_path, clock, carry=0.004, **over):
    cfg = make_cfg(tmp_path, profile="default", **over)
    return build_pair(tmp_path, clock, cfg, carry=carry)


async def fill_btc_long(ctl, clock, txf, hlf, tx_ex):
    await step(ctl, clock, txf, hlf)
    o = tx_ex.order(ctl.work["BTC"])
    assert o is not None and not o.is_ask and o.tif == "post_only"
    clock.advance(0.4)
    tx_ex.advance(clock.t)
    sell_through(txf, "BTC", 79999.0)
    assert tx_ex.pos_units("BTC") > 0


# ---------------------------------------------------------------- carry first, collateral split

async def test_defaults_hold_nothing_when_no_carry_pays(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock, carry=0.0005)  # below the 0.00074 %/h bar
    await step(ctl, clock, txf, hlf, n=3)
    assert tx_ex.live_orders() == [] and all(p.dir == 0 for p in ctl.plans.values())


async def test_collateral_split_caps_the_notional_by_the_txflow_leg(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock)
    assert ctl.tx.equity() == pytest.approx(250.0) and ctl.hl.equity() == pytest.approx(250.0)
    assert ctl.total_target_usd() == pytest.approx(250.0 * 5.0 * 0.95)        # 5x on each leg's own equity
    ctl.hl.funding_paid = -50.0                           # the hedge leg lost $50: it binds now
    assert ctl.total_target_usd() == pytest.approx(200.0 * 5.0 * 0.95)


# ---------------------------------------------------------------- maker-first hedges

async def test_a_txflow_fill_is_hedged_with_a_maker_order_that_fills_on_a_real_trade(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock)
    await fill_btc_long(ctl, clock, txf, hlf, tx_ex)
    await step(ctl, clock, txf, hlf, s=0.1)
    mk = ctl.maker_hedge("BTC")
    assert mk is not None and mk.is_ask and mk.tif == "post_only" and mk.price == pytest.approx(80091.0)
    clock.advance(0.4)
    hl_ex.advance(clock.t)
    buy_through(hlf, "BTC", 80092.0)                      # a taker buys through our resting ask
    await step(ctl, clock, txf, hlf, s=0.1)
    assert abs(tx_ex.pos_units("BTC") + hl_ex.pos_units("BTC")) < 1e-9
    f = hl_ex.fills[-1]
    assert f.maker and f.fee_usd == pytest.approx(f.price * f.size * 1.5e-4)
    assert ctl.ledger.maker_hedge_usd > 0 and ctl.ledger.taker_hedge_usd == 0
    assert ctl.ledger.maker_edge_usd > 0                  # both maker fills earned spread against their mids


async def test_an_unfilled_maker_hedge_becomes_an_ioc_after_the_wait(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock)
    await fill_btc_long(ctl, clock, txf, hlf, tx_ex)
    for _ in range(40):                                   # no Hyperliquid trades at our price
        await step(ctl, clock, txf, hlf, s=0.5)
        if hl_ex.pos_units("BTC"):
            break
    assert abs(tx_ex.pos_units("BTC") + hl_ex.pos_units("BTC")) < 1e-9
    assert not hl_ex.fills[-1].maker and ctl.ledger.taker_hedge_usd > 0
    assert ctl.ledger.forced_flattens == 0                # escalation came before the legging cap (30 s)


async def test_an_adverse_move_escalates_at_once(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock)
    await fill_btc_long(ctl, clock, txf, hlf, tx_ex)
    await step(ctl, clock, txf, hlf, s=0.1)
    await step(ctl, clock, txf, hlf, s=0.1)               # naked timer starts
    assert ctl.maker_hedge("BTC") is not None
    txf.set("BTC", 79960.0, 79960.1)                      # -5 bps against the long
    for _ in range(4):
        await step(ctl, clock, txf, hlf, s=0.3)
    assert abs(tx_ex.pos_units("BTC") + hl_ex.pos_units("BTC")) < 1e-9 and not hl_ex.fills[-1].maker
    assert clock.t - 1_800_000_000.0 < 10


async def test_a_resting_hedge_is_replaced_when_the_net_grows(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock)
    await fill_btc_long(ctl, clock, txf, hlf, tx_ex)
    await step(ctl, clock, txf, hlf, s=0.1)
    first = ctl.maker_hedge("BTC")
    tx_ex.book.get("BTC").size += 0.002                   # another TxFlow fill lands
    await step(ctl, clock, txf, hlf, s=0.4)
    await step(ctl, clock, txf, hlf, s=0.4)
    await step(ctl, clock, txf, hlf, s=0.4)
    now = ctl.maker_hedge("BTC")
    assert now is not None and now.cid != first.cid
    cap = ctl.cfg["risk"]["max_order_usd"] * 0.98 / hlf.books["BTC"].mid     # one slice at most
    assert now.size == pytest.approx(min(tx_ex.pos_units("BTC"), cap), abs=1e-5)


async def test_the_gate_refuses_a_second_hedge_while_one_rests(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock)
    await fill_btc_long(ctl, clock, txf, hlf, tx_ex)
    await step(ctl, clock, txf, hlf, s=0.4)
    assert ctl.maker_hedge("BTC") is not None
    with pytest.raises(Exception) as e:                   # net counts the resting hedge: nothing left to hedge
        ctl.hl.risk.approve(Place("BTC", True, 80090.0, 0.001, 77, tif="ioc", tag="hedge"))
    assert "hedge-wrong-way" in str(e.value)


async def test_the_daily_taker_cap_puts_the_bot_on_hold_only(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock, hedge={"taker_cap_usd_day": 100.0})
    await fill_btc_long(ctl, clock, txf, hlf, tx_ex)
    for _ in range(40):
        await step(ctl, clock, txf, hlf, s=0.5)
        if ctl.hold_only:
            break
    assert ctl.hold_only and "taker" in ctl.hold_only["reason"]
    assert "hold-only" in ctl.entry_blockers("ETH", 0.01)
    assert ctl.hold_only["until"] == (int(clock.t // 86400) + 1) * 86400.0


# ---------------------------------------------------------------- weekly budget, scorecard

async def test_the_weekly_cost_budget_puts_the_bot_on_hold_only_until_the_next_epoch(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock, budget={"weekly_cost_usd": 0.01})
    await fill_btc_long(ctl, clock, txf, hlf, tx_ex)
    await step(ctl, clock, txf, hlf, s=0.5, n=40)
    assert ctl.hold_only and "weekly net cost" in ctl.hold_only["reason"]
    assert ctl.hold_only["until"] == ctl.ledger.epoch + 7 * 86400
    assert not [o for o in tx_ex.live_orders() if o.status != "cancelling"]
    clock.t = ctl.hold_only["until"] + 1                  # the next epoch: a fresh budget
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    assert ctl.hold_only is None


async def test_the_scorecard_tracks_net_pnl(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = default_pair(tmp_path, clock)
    await fill_btc_long(ctl, clock, txf, hlf, tx_ex)
    await step(ctl, clock, txf, hlf, s=0.5, n=40)
    L = ctl.ledger.as_dict()
    assert L["start_equity"] == pytest.approx(500.0)
    assert L["pnl_usd"] == pytest.approx(ctl.pair_equity() - 500.0, abs=1e-3)
    assert "funding_usd" in L and L["taker_hedge_usd"] >= 0


# ---------------------------------------------------------------- audit 3

async def test_a3_high1_a_large_short_is_unwound_not_vetoed(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)             # max_order_usd 750
    hl_ex.book.get("BTC").size = -0.0225                                  # a ~$1,800 short on the hedge leg
    hl_ex.book.get("BTC").avg_px = 80090.0
    await ctl._unwind(ctl.hl, "BTC", 0.0225)
    o = hl_ex.order(ctl.unwind_cid.get((HEDGE, "BTC")))
    assert o is not None and not o.is_ask and o.price * o.size <= 750.0


async def test_a3_med1_the_naked_age_bounds_the_wait_even_when_hedges_keep_retrying(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    hl_ex.unsettled = lambda sym: sym == "BTC"
    for _ in range(int(ctl.d["hedge"]["stale_s"] / 0.5) + 6):
        ctl.hedge_at["BTC"] = clock.t                      # every retry restarts the hedge clock
        await step(ctl, clock, txf, hlf)
        if ctl.ledger.forced_flattens:
            break
    assert ctl.ledger.forced_flattens == 1
    assert clock.t - 1_800_000_000.0 < ctl.d["hedge"]["stale_s"] + 4


async def test_a3_med2_hedges_run_before_stuck_cancel_resends(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    calls = []
    tx_ex.stuck_cancels = lambda now: calls.append("stuck") or []
    orig = ctl._hedge

    async def spy(sym, now):
        calls.append("hedge")
        return await orig(sym, now)
    ctl._hedge = spy
    await ctl.safety_tick()
    assert calls.index("stuck") > max(i for i, c in enumerate(calls) if c == "hedge")


async def test_a3_med3_a_lost_unwind_stops_blocking_after_stale_s(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    tx_ex.orders[42] = LiveOrder(42, "BTC", True, 79990.0, 0.001, 0.001, clock.t, clock.t, "pending", tif="ioc")
    tx_ex.orders[42].active_at = 1e18
    ctl.unwind_cid[(TX, "BTC")], ctl.unwind_at[(TX, "BTC")] = 42, clock.t
    assert ctl.unwind_live(ctl.tx, "BTC")
    clock.advance(ctl.d["hedge"]["stale_s"] + 1)
    assert not ctl.unwind_live(ctl.tx, "BTC")


def test_a3_l1_a_mangled_tuning_file_never_stops_the_start(tmp_path):
    from lbot.strategies.dn_config import DN_DEFAULTS
    import copy
    clock = Clock()
    p = tmp_path / "t.json"
    want = DN_DEFAULTS["dn"]["hedge"]["slip_bps"]
    for content in ("[1, 2]", json.dumps({"overrides": {"hedge.slip_bps": float("nan")}, "base": {"hedge.slip_bps": want}}),
                    json.dumps({"overrides": {}, "base": {"entry.offset_ticks": -1},
                                "climb": {"best": "x", "phase": "nope"}})):
        p.write_text(content)
        d = copy.deepcopy(DN_DEFAULTS["dn"])
        Tuner(d, enabled=True, clock=clock, state_path=p)
        assert d["hedge"]["slip_bps"] == want


async def test_a3_l2_a_stale_outage_start_is_ignored(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    ctl.hl.down_since = clock.t - 3 * 3600                 # saved by a run that died hours ago
    ctl.save_state()
    ctl2 = PairController(ctl.cfg, "paper", ctl.tx, ctl.hl, ctl.journal, ctl.pair_risk, ctl.fb, clock=clock,
                          state_path=ctl.state_path)
    assert "hedge" not in ctl2._restored_down


def test_a3_l4_a_measured_zero_cost_counts_in_the_mean():
    from lbot.strategies.dn_config import DN_DEFAULTS
    import copy
    clock = Clock()
    t = Tuner(copy.deepcopy(DN_DEFAULTS["dn"]), enabled=True, clock=clock)
    for sym, bps in (("BTC", 0.0), ("ETH", 2.0), ("SOL", 4.0)):      # all under the 0.01 %/h cap
        for _ in range(12):
            clock.advance(1)
            t.observe(Sample(clock.t, sym, 500.0, 500.0 * bps / 1e4, 0.5, 1.0, 30.0, -1))
        t.observe_held(sym, 1000.0, 48.0)
    adj = t.cost_adjustments(["BTC", "ETH", "SOL"])
    assert adj["BTC"] < 0 and adj["ETH"] == pytest.approx(0.0, abs=1e-9) and adj["SOL"] > 0


async def test_a3_l4_stop_does_not_resend_cancels_for_orders_already_cancelling(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf)
    (tmp_path / "STOP").write_text("")
    sent = []
    orig = tx_ex.submit

    async def spy(ops):
        sent.extend(a.op for a in ops)
        return await orig(ops)
    tx_ex.submit = spy
    await ctl.safety_tick()
    n = len(sent)
    clock.advance(0.1)
    await ctl.safety_tick()                               # still cancelling: no second CancelAll
    assert n >= 1 and len(sent) == n
