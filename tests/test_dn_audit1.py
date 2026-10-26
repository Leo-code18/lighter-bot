"""Regression tests for the independent audit of a75a729 (docs/delta-neutral-audit.md): one test per finding."""
import asyncio
import json

import pytest

from lbot import config as core
from lbot.marketdata import Trade
from lbot.orders import Cancel, Place, _mint
from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import HEDGE, TX
from dn_fixtures import HL_SPECS, Clock, build_pair, make_cfg, sell_through, step, tick_all
from test_dn_hyperliquid import Script, hedge, make_ex
from test_dn_pair import open_btc


@pytest.fixture
def clock():
    return Clock()


# ---------------------------------------------------------------- H1: stuck TxFlow cancels are re-sent

async def test_h1_stuck_cancels_are_resent_every_safety_tick(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    sent = []

    def stuck(now):
        return [_mint(Cancel("BTC", 123), "cancel", now)]
    tx_ex.stuck_cancels = stuck
    orig = tx_ex.submit

    async def spy(ops):
        sent.extend(ops)
        return await orig(ops)
    tx_ex.submit = spy
    await step(ctl, clock, txf, hlf)
    assert any(isinstance(a.op, Cancel) and a.op.cid == 123 for a in sent)


async def test_h1_an_unwind_blocked_by_our_own_order_cancels_that_market(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    bid = next(o for o in tx_ex.live_orders("ETH"))
    tx_ex.book.get("ETH").size = 0.2                          # pretend we hold ETH: an unwind sells into our bid
    await ctl._unwind(ctl.tx, "ETH", 0.2)
    assert ctl.tx.risk.last_veto == "self-cross"
    assert tx_ex.order(bid.cid).status == "cancelling"        # CancelAll(ETH) went out


# ---------------------------------------------------------------- H2: ghost hedges never block forever

async def test_h2_a_ghost_hedge_stops_counting_as_in_flight(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    hlf.books["BTC"].bids.clear()
    hlf.books["BTC"]._dirty = True
    ctl.hedge_cid["BTC"], ctl.hedge_at["BTC"] = 999, clock.t
    from lbot.orders import LiveOrder
    hl_ex.orders[999] = LiveOrder(999, "BTC", True, 80000.0, 0.005, 0.005, clock.t, clock.t, "pending", tif="ioc")
    hl_ex.orders[999].active_at = 1e18                        # never activates
    assert ctl.hedge_busy("BTC")
    clock.advance(ctl.d["hedge"]["stale_s"] + 1)
    assert not ctl.hedge_busy("BTC")


async def test_h2_adapter_drops_an_ioc_tracked_past_its_expiry_and_adopts(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    sc.order_resp = {"status": "ok", "response": {"data": {"statuses": [{"resting": {"oid": 5}}]}}}
    await ex.submit([hedge(clock)])                          # an IOC answered 'resting' (should not happen)
    assert ex.order(7) is not None
    clock.advance(20)
    sc.state = {"assetPositions": [{"position": {"coin": "BTC", "szi": "0.004"}}],
                "marginSummary": {"accountValue": "1000"}, "time": int(clock.t * 1000)}
    await ex._reconcile()
    assert ex.order(7) is None and ex.pos_units("BTC") == pytest.approx(0.004)


async def test_h2_every_terminal_status_settles_an_unknown_order(clock, tmp_path):
    for status in ("iocCancelRejected", "perpMarginRejected", "filled", "canceled"):
        ex, sc, _ = await make_ex(clock, tmp_path)
        sc.raise_on_order = asyncio.TimeoutError()
        await ex.submit([hedge(clock)])
        sc.order_status = {"status": "order", "order": {"status": status}}
        clock.advance(8)
        await ex._reconcile()
        assert ex.order(7) is None and not ex._unknown, status


# ---------------------------------------------------------------- M1: a failing loop fails closed

async def test_m1_five_failed_ticks_cancel_everything_and_stop(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf)
    assert tx_ex.live_orders()
    ctl.d["tick_s"] = 0.0

    async def broken():
        return True
    await asyncio.wait_for(ctl._loop("main", broken, 0.0, None), 5)
    assert ctl.fatal and ctl._stop_req
    assert all(o.status == "cancelling" for o in tx_ex.live_orders())


async def test_m1_stop_still_works_when_trading_raises(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf)

    def boom(*a):
        raise RuntimeError("bug")
    ctl._trade = boom
    (tmp_path / "STOP").write_text("")
    clock.advance(0.5)
    await ctl.safety_tick()
    assert all(o.status == "cancelling" for o in tx_ex.live_orders())


# ---------------------------------------------------------------- M2: hedge gate vs entry gate

async def test_m2_hedges_pass_with_a_wide_spread_and_entries_stop(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    hlf.set("BTC", 80060.0, 80120.0)                         # 7.5 bps spread
    assert "hedge-spread" in ctl.entry_blockers("ETH", 0.01) or "hedge-spread" in ctl.entry_blockers("BTC", 0.001)
    await step(ctl, clock, txf, hlf, s=0.1)
    await step(ctl, clock, txf, hlf, s=0.5)
    assert hl_ex.pos_units("BTC") < 0                        # the hedge went through


# ---------------------------------------------------------------- M3: Hyperliquid bookkeeping

async def test_m3_settled_fill_is_adopted_before_another_hedge(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    sc.raise_on_order = asyncio.TimeoutError()
    await ex.submit([hedge(clock)])
    sc.order_status = {"status": "order", "order": {"status": "filled"}}
    clock.advance(8)
    sc.state = {"assetPositions": [{"position": {"coin": "BTC", "szi": "0.005"}}],
                "marginSummary": {"accountValue": "1000"}, "time": int(clock.t * 1000)}
    await ex._reconcile()
    assert ex.pos_units("BTC") == pytest.approx(0.005) and not ex.unsettled("BTC")


async def test_m3_response_only_fill_reaches_the_ledger_and_late_stream_fills_do_not_double(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    fills = []
    ex.on_fill = fills.append
    sc.order_resp = {"status": "ok", "response": {"data": {"statuses": [
        {"filled": {"totalSz": "0.005", "avgPx": "80080", "oid": 600}}]}}}
    await ex.submit([hedge(clock)])
    clock.advance(4)
    sc.state = {"assetPositions": [{"position": {"coin": "BTC", "szi": "-0.005"}}],
                "marginSummary": {"accountValue": "999"}, "time": int(clock.t * 1000)}
    await ex._reconcile()
    assert len(fills) == 1 and fills[0].size == pytest.approx(0.005) and not fills[0].maker
    ex.handle_ws({"channel": "userFills", "data": {"fills": [
        {"coin": "BTC", "px": "80080", "sz": "0.005", "side": "A", "oid": 600, "tid": 77, "fee": "0.18",
         "time": int(clock.t * 1000) - 2000}]}})
    assert ex.pos_units("BTC") == pytest.approx(-0.005)        # already in the adopted position


async def test_m3_unhealthy_until_a_read_is_adopted_after_reconnect(clock, tmp_path):
    ex, sc, _ = await make_ex(clock, tmp_path)
    assert ex.healthy()
    ex._need_adopt = True
    assert not ex.healthy()
    sc.state["time"] = int(clock.t * 1000)
    await ex._reconcile()
    assert ex.healthy()


# ---------------------------------------------------------------- M5: nothing new once closing

async def test_m5_after_stop_only_cancels_go_out(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    ctl.request_stop()
    n = tx_ex.submitted
    res = await ctl.send(ctl.tx, [Place("BTC", False, 79990.0, 0.001, 5, tag="entry")])
    assert res == [None] and tx_ex.submitted == n


# ---------------------------------------------------------------- L2: unwind in a wide TxFlow spread

async def test_l2_unwind_priced_from_mid_passes_the_gate_in_a_wide_spread(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    await ctl._cancel_work("test")
    clock.advance(0.5)
    tx_ex.advance(clock.t)
    txf.set("BTC", 79920.0, 80080.0)                         # 20 bps spread
    n = len(tx_ex.fills)
    await ctl._unwind(ctl.tx, "BTC", tx_ex.pos_units("BTC"))
    assert ctl.unwind_cid.get((TX, "BTC")) is not None       # approved and sent (not vetoed unwind-slippage)


# ---------------------------------------------------------------- L4: loss halt

async def test_l4_loss_halt_without_flatten_keeps_positions_and_stays_flat_after(tmp_path, clock):
    cfg = make_cfg(tmp_path)
    cfg["risk"]["flatten_on_loss_halt"] = False
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    pos = tx_ex.pos_units("BTC")
    ctl.pair_risk.start_equity += 100.0
    await step(ctl, clock, txf, hlf, s=0.5, n=46)          # past dn.loss_confirm_s
    assert ctl.pair_risk.loss_halt and ctl.exit_all
    assert tx_ex.pos_units("BTC") == pytest.approx(pos)      # held, not flattened


# ---------------------------------------------------------------- L5: pause survives restart; resume clears rate halts

async def test_l5_kill_survives_a_restart_and_resume_clears_leg_rate_halts(tmp_path, clock):
    from lbot.strategies.delta_neutral import PairController
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    ctl.pair_risk.paused = "killed from console"
    ctl.save_state()
    ctl2 = PairController(ctl.cfg, "paper", ctl.tx, ctl.hl, ctl.journal, ctl.pair_risk.__class__(
        ctl.pair_risk.p, 2000.0, ctl.tx.specs, tmp_path, clock=clock), ctl.fb, clock=clock, state_path=ctl.state_path)
    assert ctl2.pair_risk.paused == "killed from console"
    ctl2.tx.risk.rate_halt = "3 rate-limit answers in 10 min"
    assert ctl2.resume() == "resumed"
    assert ctl2.tx.risk.rate_halt is None and json.loads(ctl.state_path.read_text())["paused"] is None


# ---------------------------------------------------------------- L6: outage of TxFlow flattens the hedge leg

async def test_l6_txflow_outage_flattens_the_hedge_leg_and_hedges_do_not_reopen_it(tmp_path, clock):
    cfg = make_cfg(tmp_path, outage={"flatten_after_min": 1.0})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    assert hl_ex.pos_units("BTC") < 0
    txf.connected = False
    for _ in range(70):
        clock.advance(1.0)
        hlf.touch()
        for s in ctl.markets:
            ctl.fb.update(TX, s, -0.001)
            ctl.fb.update(HEDGE, s, 0.001)
        await tick_all(ctl)
    assert ctl.urgent_flatten and hl_ex.pos_units("BTC") == pytest.approx(0.0)
    tx_btc = tx_ex.pos_units("BTC")
    txf.connected = True                                    # TxFlow returns: its now-naked leg is closed, HL stays flat
    for _ in range(6):
        clock.advance(0.5)
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
    assert tx_btc > 0 and tx_ex.pos_units("BTC") == pytest.approx(0.0) and hl_ex.pos_units("BTC") == pytest.approx(0.0)


# ---------------------------------------------------------------- L10, L11

def test_l10_config_refuses_unhedgeable_tolerance_and_oversized_weights(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg["dn"]["legging"]["tolerance_usd"] = 5.0
    with pytest.raises(core.ConfigError, match="tolerance_usd"):
        dncfg.validate_dn(cfg)
    # the per-market inventory cap is now DERIVED (alloc.max_weight x the pair notional), so weights can never
    # outgrow it; a config that tries to set it is refused instead
    p = tmp_path / "config.dn.yaml"
    p.write_text("risk:\n  max_inventory_usd: 1000\n", encoding="utf-8")
    with pytest.raises(core.ConfigError, match="max_inventory_usd is derived"):
        dncfg.load_dn_config(p, root=tmp_path)
    rp = dncfg.leg_risk_params(make_cfg(tmp_path), "txflow")
    assert rp["max_inventory_usd"] == pytest.approx(0.6 * 2850.0)          # mechanics: 0.6 x min(3000, 3x1000x0.95)


async def test_l11_a_hedge_never_takes_the_hedge_leg_past_the_inventory_cap(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    tx_ex.book.get("BTC").size = 0.03                        # a (mis)read TxFlow position of ~$2,400
    hl_ex.book.get("BTC").size = -0.0215                      # hedge leg already at ~$1,720
    with pytest.raises(Exception) as e:
        ctl.hl.risk.approve(Place("BTC", True, 80080.0, 0.0085, 1, tif="ioc", tag="hedge"))
    assert "hedge-max-inventory" in str(e.value)


# ---------------------------------------------------------------- loop 3: self-trade on the tape pauses

async def test_self_trade_on_the_tape_pauses_the_bot(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    ctl.account = "0xabc"
    ctl.on_tape("BTC", [Trade("BTC", 1, 80000.0, 0.001, 0, True, "0xABC", "0xabc")])
    assert ctl.pair_risk.paused and "self-trade" in ctl.pair_risk.paused
    ctl.pair_risk.paused = None
    ctl.on_tape("BTC", [Trade("BTC", 2, 80000.0, 0.001, 0, True, "0xabc", "0xdef")])
    assert ctl.pair_risk.paused is None


# ---------------------------------------------------------------- loop 1 wiring

async def test_every_hedged_fill_gives_the_tuner_a_cost_sample(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.1)
    await step(ctl, clock, txf, hlf, s=0.4)
    s = ctl.tuner.samples[-1]
    tx_fee = tx_ex.fills[0].fee_usd
    hl_fee = hl_ex.fills[-1].fee_usd
    assert s.sym == "BTC" and s.notional > 0 and s.arm == -1 and s.wait_s is not None
    assert s.cost_usd == pytest.approx(tx_fee + hl_fee + ctl.ledger.legging_cost, rel=1e-6)
    assert s.slip_bps is not None and s.delay_s < 1.0
