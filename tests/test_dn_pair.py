"""The pair's behaviour end to end on two simulated venues: hedging, legging cap, STOP, kill, loss halt,
outage, liquidation guard, self-cross, min hold."""
import pytest

from lbot.orders import Place
from lbot.strategies.delta_neutral import HEDGE, TX
from dn_fixtures import Clock, build_pair, buy_through, make_cfg, sell_through, step, tick_all


@pytest.fixture
def clock():
    return Clock()


def net(ctl, s):
    return ctl.tx.exchange.pos_units(s) + ctl.hl.exchange.pos_units(s)


def refresh_funding(ctl, carry=0.002):
    for s in ctl.markets:
        ctl.fb.update(TX, s, -carry / 2)
        ctl.fb.update(HEDGE, s, carry / 2)


async def open_btc(ctl, clock, txf, hlf):
    """First tick plans and rests TxFlow bids; a seller trades through BTC; the next ticks hedge it."""
    await step(ctl, clock, txf, hlf)
    o = ctl.tx.exchange.order(ctl.work["BTC"])
    assert o is not None and not o.is_ask and o.tif == "post_only" and o.tag == "entry"
    clock.advance(0.4)
    ctl.tx.exchange.advance(clock.t)
    sell_through(txf, "BTC", 79999.0)
    assert ctl.tx.exchange.pos_units("BTC") > 0


async def test_every_txflow_fill_is_hedged_within_a_second(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    filled = tx_ex.pos_units("BTC")
    t_fill = clock.t
    await step(ctl, clock, txf, hlf, s=0.1)                 # hedge IOC sent
    o = hl_ex.order(ctl.hedge_cid["BTC"])
    assert o is not None and o.is_ask and o.tif == "ioc" and o.tag == "hedge" and not o.reduce_only
    await step(ctl, clock, txf, hlf, s=0.4)                 # Hyperliquid latency passes: filled
    assert hl_ex.pos_units("BTC") == pytest.approx(-filled)
    assert abs(net(ctl, "BTC")) < 1e-9
    assert clock.t - t_fill < 1.0
    assert hl_ex.fills[-1].maker is False and hl_ex.fills[-1].fee_usd > 0


async def test_txflow_orders_are_always_post_only_makers(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf, n=3)
    orders = tx_ex.live_orders()
    assert orders and all(o.tif == "post_only" for o in orders)
    assert all(o.price <= txf.books[o.symbol].best_bid for o in orders if not o.is_ask)


async def test_legging_cap_flattens_the_naked_txflow_leg(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    hlf.books["BTC"].bids.clear()                           # nothing to sell into on the hedge venue
    hlf.books["BTC"]._dirty = True
    for _ in range(30):                                     # 15 s > legging.max_s (10 s)
        await step(ctl, clock, txf, hlf)
        hlf.books["BTC"].bids.clear()
        hlf.books["BTC"]._dirty = True
        if ctl.ledger.forced_flattens:
            break
    assert ctl.ledger.forced_flattens == 1
    assert ctl.cooldown_until > clock.t
    await step(ctl, clock, txf, hlf, s=0.5, n=2)            # the reduce-only IOC lands on TxFlow
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0)
    unwind = [f for f in tx_ex.fills if not f.maker]
    assert unwind and unwind[-1].is_ask
    assert "legging-cooldown" in ctl.entry_blockers("BTC", 0.001)


async def test_legging_gap_flattens_before_the_timer(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    ctl.hl.down_since = clock.t                             # hedge venue unusable ...
    hlf.connected = False
    txf.set("BTC", 79700.0, 79700.1)                        # ... and BTC drops ~37 bps: past max_gap_bps (25)
    await step(ctl, clock, txf, hlf, s=0.5)
    await step(ctl, clock, txf, hlf, s=0.5)
    assert ctl.ledger.forced_flattens == 1
    assert clock.t - 1_800_000_000.0 < 10                   # well before legging.max_s


async def test_stop_file_cancels_everything_and_flattens_nothing(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)            # hedged
    pos = (tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC"))
    assert tx_ex.live_orders()                              # other markets still have resting bids
    (tmp_path / "STOP").write_text("")
    n_tx, n_hl = tx_ex.submitted, hl_ex.submitted
    await step(ctl, clock, txf, hlf, s=0.5, n=4)
    assert not [o for o in tx_ex.live_orders() if o.status != "cancelling"]
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    assert tx_ex.live_orders() == [] and hl_ex.live_orders() == []
    assert (tx_ex.submitted, hl_ex.submitted) == (n_tx, n_hl)    # not one new order
    assert (tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")) == pos   # nothing flattened


async def test_stop_blocks_even_the_hedge_and_says_so(tmp_path, clock, caplog):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    (tmp_path / "STOP").write_text("")
    with caplog.at_level("ERROR"):
        await step(ctl, clock, txf, hlf, s=31)
    assert hl_ex.pos_units("BTC") == 0 and hl_ex.submitted == 0
    assert "NAKED" in caplog.text and "NOTHING is flattened" in caplog.text
    with pytest.raises(Exception):
        ctl.hl.risk.approve(Place("BTC", True, 80000.0, 0.001, 99, tif="ioc", tag="hedge"))


async def test_kill_cancels_resting_orders_but_keeps_hedging(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    ctl.pair_risk.paused = "killed from console"
    await step(ctl, clock, txf, hlf, s=0.5, n=3)
    assert not [o for o in tx_ex.live_orders() if o.status != "cancelling"]
    assert abs(net(ctl, "BTC")) < 1e-9                       # the pending fill was still hedged
    assert ctl.pair_risk.resume() == "resumed"


async def test_pair_daily_loss_flattens_both_legs(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    ctl.pair_risk.start_equity += 100.0                    # as if the pair had lost $100 today
    ctl.pair_risk.day.save(ctl.pair_risk.utc_day(), ctl.pair_risk.start_equity)
    for _ in range(12):
        await step(ctl, clock, txf, hlf, s=0.5)
    assert ctl.pair_risk.loss_halt
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0)
    assert hl_ex.pos_units("BTC") == pytest.approx(0.0)


async def test_hedge_venue_outage_cancels_txflow_entries_then_flattens_after_the_limit(tmp_path, clock):
    cfg = make_cfg(tmp_path, outage={"flatten_after_min": 1.0})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    tx_btc = tx_ex.pos_units("BTC")
    hlf.connected = False
    clock.advance(0.5)
    txf.touch()
    await tick_all(ctl)
    assert ctl.hl.down_since is not None
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    assert not [o for o in tx_ex.live_orders() if o.status != "cancelling"]   # nothing that could fill unhedged
    assert tx_ex.pos_units("BTC") == pytest.approx(tx_btc)                   # held, not flattened yet
    for _ in range(70):
        clock.advance(1.0)
        txf.touch()
        refresh_funding(ctl)
        await tick_all(ctl)
    assert ctl.urgent_flatten and "unreachable" in ctl.pair_risk.paused
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0)
    hlf.connected = True                                   # the hedge venue returns: its naked short is closed
    await step(ctl, clock, txf, hlf, s=0.5, n=3)
    assert hl_ex.pos_units("BTC") == pytest.approx(0.0)


async def test_unwind_never_crosses_our_own_resting_order(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    eth = ctl.tx.exchange.order(ctl.work["ETH"])
    assert eth is not None and not eth.is_ask
    # an ETH sell IOC at or below our own resting ETH bid would trade with ourselves: the gate refuses it
    tx_ex.book.get("ETH").size = 0.01                       # pretend we hold ETH so reduce-only is legal
    with pytest.raises(Exception) as e:
        ctl.tx.risk.approve(Place("ETH", True, eth.price - 1.0, 0.01, 77, tif="ioc", reduce_only=True, tag="unwind"))
    assert "self-cross" in str(e.value)


async def test_liquidation_guard_halves_the_market_pairwise(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    before = tx_ex.pos_units("BTC")
    hl_ex.liq_distance_pct = lambda s: 5.0 if s == "BTC" else None
    await step(ctl, clock, txf, hlf, s=0.5, n=8)
    assert tx_ex.pos_units("BTC") == pytest.approx(before / 2, rel=0.05)
    assert abs(net(ctl, "BTC")) * 80000 < 15
    assert "liq-reduce" in ctl.entry_blockers("ETH", 0.01) or not ctl.liq_reduce


async def test_hedge_gate_rules(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    n = net(ctl, "BTC")
    assert n > 0
    hr = ctl.hl.risk
    mid = hlf.books["BTC"].mid
    ok = hr.approve(Place("BTC", True, mid * 0.9995, n, 1, tif="ioc", tag="hedge"))
    assert ok.op.size == n
    for op, why in [
        (Place("BTC", False, mid * 1.0005, n, 2, tif="ioc", tag="hedge"), "hedge-wrong-way"),
        (Place("BTC", True, mid * 0.9995, n * 3, 3, tif="ioc", tag="hedge"), "hedge-overshoot"),
        (Place("BTC", True, mid * 0.98, n, 4, tif="ioc", tag="hedge"), "hedge-slippage"),
        (Place("BTC", True, mid * 0.9995, n, 5, tif="gtc", tag="hedge"), "hedge-must-be-ioc-or-post-only"),
    ]:
        with pytest.raises(Exception) as e:
            hr.approve(op)
        assert why in str(e.value)
    with pytest.raises(Exception) as e:                     # the TxFlow leg never sends hedges
        ctl.tx.risk.approve(Place("BTC", True, 80000.0, n, 6, tif="ioc", tag="hedge"))
    assert "hedge-wrong-leg" in str(e.value)


async def test_entries_wait_while_a_fill_is_naked_or_the_basis_is_off(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    assert "naked-leg" in ctl.entry_blockers("BTC", 0.001)
    with pytest.raises(Exception) as e:
        ctl.tx.risk.approve(Place("BTC", False, 80000.0, 0.001, 9, tag="entry"))
    assert "pair:" in str(e.value)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    ctl.basis.last["ETH"] = ctl.basis.ema["ETH"] + 10.0       # basis 10 bps off its average
    assert "basis-off" in ctl.entry_blockers("ETH", 0.01)


async def test_positions_are_held_for_hours_not_seconds(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    p0 = {s: (p.dir, p.usd) for s, p in ctl.plans.items()}
    refresh_funding(ctl, carry=-0.01)                       # funding flips hard against the position
    for _ in range(10):
        await step(ctl, clock, txf, hlf, s=60)
        refresh_funding(ctl, carry=-0.01)
    assert {s: (p.dir, p.usd) for s, p in ctl.plans.items()} == p0    # 10 min later: still held
    assert not [o for o in tx_ex.live_orders() if o.is_ask]          # no closing order yet


async def test_restart_adopts_the_positions_the_venues_report(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    tx_ex.book.get("SOL").size = -5.0                        # a short left from an earlier run
    ctl.sync_plans_to_positions()
    assert ctl.plans["SOL"].dir == -1 and ctl.plans["SOL"].units == -5.0
