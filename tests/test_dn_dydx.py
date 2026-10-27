"""dYdX v4 as the pair's primary leg (paper only): the public feed, the taker entry/exit path, one-direction carry
with the level exit, and the gate (paper only; live needs Jenson's eligibility flag)."""
import pytest

from lbot.dydx import DYDX_ENVS, DydxFeed
from lbot.envs import EnvError
from lbot.markets import MarketSpec
from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, MarketPlan, Planner
from dn_fixtures import Clock, build_pair, make_cfg, step

H = 3600.0
XMR = {"XMR": MarketSpec("XMR", 30, 2, 2, 0.01, 0.0)}


@pytest.fixture
def clock():
    return Clock()


def test_dydx_feed_snapshot_deltas_uncross_and_trade_side(clock):
    f = DydxFeed(DYDX_ENVS["dydx"], XMR, clock=clock)
    trades = []
    f.on_trades.append(lambda s, t: trades.extend(t))
    f.handle({"type": "subscribed", "channel": "v4_orderbook", "id": "XMR-USD",
              "contents": {"bids": [{"price": "602.24", "size": "1.66"}, {"price": "601.00", "size": "5"}],
                           "asks": [{"price": "604.76", "size": "5"}]}})
    bk = f.books["XMR"]
    assert bk.ready and bk.best_bid == pytest.approx(602.24) and bk.best_ask == pytest.approx(604.76)
    f.handle({"type": "channel_data", "channel": "v4_orderbook", "id": "XMR-USD",
              "contents": {"bids": [["602.24", "0"], ["603.00", "2"]]}})
    assert bk.best_bid == pytest.approx(603.00)
    f.handle({"type": "channel_data", "channel": "v4_orderbook", "id": "XMR-USD",
              "contents": {"bids": [["605.00", "1"]]}})                   # crosses the stale 604.76 ask
    assert bk.best_bid == pytest.approx(605.00) and bk.best_ask is None or bk.best_ask > bk.best_bid
    assert f.uncrossed == 1
    f.handle({"type": "subscribed", "channel": "v4_trades", "id": "XMR-USD",
              "contents": {"trades": [{"id": "a", "side": "BUY", "size": "1", "price": "604"}]}})
    assert trades == []                                                   # the subscribe snapshot is history
    f.handle({"type": "channel_data", "channel": "v4_trades", "id": "XMR-USD",
              "contents": {"trades": [{"id": "b", "side": "SELL", "size": "0.5", "price": "603"},
                                      {"id": "a", "side": "BUY", "size": "1", "price": "604"}]}})
    assert len(trades) == 1 and trades[0].taker_is_buy is False and trades[0].size == 0.5


def taker_cfg(tmp_path, **over):
    cfg = make_cfg(tmp_path, entry={"mode": "taker", "taker_slip_bps": 40.0, "taker_depth_frac": 0.5},
                   carry={"directions": [-1]}, **over)
    cfg["risk"]["max_dev_bps"] = 150.0                                 # thin dYdX books: the XMR config's value
    return cfg


async def test_taker_entries_are_iocs_sized_to_the_book_and_hedged(tmp_path, clock):
    cfg = taker_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=-0.004)   # the primary leg pays more
    for s in ("BTC", "ETH", "SOL"):
        txf.set(s, *{"BTC": (80000.0, 80000.1), "ETH": (2400.00, 2400.01), "SOL": (100.00, 100.01)}[s], size=0.004
                if s == "BTC" else 50.0)
    await step(ctl, clock, txf, hlf, s=0.5, n=3)
    assert ctl.plans["BTC"].dir == -1                                     # short the primary, long the hedge
    assert tx_ex.pos_units("BTC") < 0                                    # an IOC took the bid
    assert abs(tx_ex.pos_units("BTC")) <= 0.004 * 0.5 + 1e-9            # at most half the depth in its limit
    await step(ctl, clock, txf, hlf, s=0.5, n=40)                       # slice by slice up to the plan
    assert tx_ex.pos_units("BTC") == pytest.approx(ctl.plans["BTC"].units, abs=0.002)
    assert abs(ctl.naked_usd("BTC")) < 15                                # and every slice was hedged
    assert not [o for o in tx_ex.live_orders() if o.tif == "post_only"]   # nothing rests in taker mode


def test_the_gate_takes_liquidity_only_inside_its_limits(tmp_path, clock):
    from lbot.orders import Place
    cfg = taker_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=-0.004)
    ctl.basis.ema["BTC"], ctl.basis.var["BTC"], ctl.basis.last["BTC"], ctl.basis._since["BTC"] = -11, 1, -11, clock.t - 9999
    gate = ctl.tx.risk
    ok = gate.approve(Place("BTC", True, 79700.0, 0.002, 1, tif="ioc", tag="entry"))     # 37.5 bps through the bid
    assert ok.op.tif == "ioc"
    with pytest.raises(Exception, match="taker-slippage"):
        gate.approve(Place("BTC", True, 79600.0, 0.002, 2, tif="ioc", tag="entry"))      # 50 bps: too far
    with pytest.raises(Exception, match="reduce-only-wrong-way"):
        gate.approve(Place("BTC", True, 79700.0, 0.002, 3, tif="ioc", reduce_only=True, tag="exit"))  # nothing held
    (tmp_path / "STOP").write_text("")
    with pytest.raises(Exception, match="halted:stop"):
        gate.approve(Place("BTC", True, 79700.0, 0.002, 4, tif="ioc", tag="entry"))


def test_one_direction_only_and_the_level_exit(tmp_path, clock):
    cfg = make_cfg(tmp_path, profile="default", carry={"directions": [-1], "exit_below_pct_h": 0.002,
                                                       "flip_confirm_h": 24.0})
    pl = Planner(cfg)
    fb = FundingBook(12.0, clock)
    fb.update(TX, "XMR", -0.004)
    fb.update(HEDGE, "XMR", 0.0)                                     # carry +0.004: long primary would earn
    assert pl.decide("XMR", MarketPlan(), fb, clock())[1] == "direction-not-traded"
    held = MarketPlan(-1, 1000.0, -1.6, clock() - 30 * H)
    fb2 = FundingBook(12.0, clock)
    fb2.update(TX, "XMR", 0.0015)
    fb2.update(HEDGE, "XMR", 0.0)                                    # short primary earns 0.0015 < 0.002 level
    assert pl.decide("XMR", held, fb2, clock(), below_since=clock() - 10 * H)[1] == "below-unconfirmed"
    assert pl.decide("XMR", held, fb2, clock(), below_since=clock() - 25 * H) == (0, "exit")
    assert pl.decide("XMR", held, fb2, clock(), below_since=None)[1] == "hold"


def test_the_dydx_leg_is_paper_only_and_live_needs_the_eligibility_flag(tmp_path):
    cfg = make_cfg(tmp_path, primary_env="dydx", hedge_env="mainnet")
    dncfg.check_pair_gate(cfg, "paper", False)
    for mode in ("testnet", "live"):
        with pytest.raises(EnvError, match="paper only"):
            dncfg.check_pair_gate(cfg, mode, mode == "live")
    bad = make_cfg(tmp_path)
    bad["dn"]["primary_env"] = "dydx"
    bad["dn"]["hedge_env"] = "rh_testnet"                            # real dYdX with a test hedge
    with pytest.raises(dncfg.core.ConfigError, match="both be real or both be test"):
        dncfg.validate_dn(bad)
    assert dncfg.primary_venue(cfg) == "dydx" and dncfg.primary_venue(make_cfg(tmp_path)) == "txflow"
