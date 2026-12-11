"""Both legs on one size grid.

Found in a paper run (11 Dec 2026, XRP on the Lighter hedge-boost pair). XRP trades in steps of 0.01 on Robinhood
Chain and of 1 on Core. The primary's entry filled 230.22, the hedge could only be 230: a fraction short for as
long as the position was held, and every hour of it journalled as "hedge smaller than the position". Lighter's
rule gives the full boost to a hedge that is "the same or larger". NVDA, AAPL, AMZN, COIN, HYPE, INTC, NEAR, VVV
and ZEC differ tenfold between the two exchanges as well. The primary's orders are now sized so that the position
they leave is one the hedge leg can match to the unit."""
import types

import pytest

from lbot.markets import MarketSpec
from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import PairController
from dn_fixtures import HL_SPECS, Clock, build_pair, buy_through, make_cfg, sell_through, step

COARSE = {**HL_SPECS, "BTC": MarketSpec("BTC", 0, 1, 3, 0.001, 10.0)}    # the hedge trades 0.001, the primary 0.0001
G = 0.001


@pytest.fixture
def clock():
    return Clock()


def one_market(tmp_path, **over):
    cfg = make_cfg(tmp_path, alloc={"mode": "equal", "max_weight": 1.0}, **over)
    cfg["markets"] = ["BTC"]
    dncfg.validate_dn(cfg)
    return cfg


def on_grid(units, g=G):
    return abs(units / g - round(units / g)) < 1e-6


# ---------------------------------------------------------------------------------------------- the step

def test_the_pair_step_is_the_coarser_of_the_two(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    assert ctl.pair_step("BTC") == pytest.approx(0.001)
    assert ctl.pair_step("ETH") == pytest.approx(0.001)       # the fixture's hedge is the finer one there: no change


def test_a_finer_hedge_changes_nothing(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path))            # hedge 0.00001, primary 0.0001
    assert ctl.pair_step("BTC") == pytest.approx(0.0001)
    assert ctl.grid_slice("BTC", 0.0, 0.00625, False) == pytest.approx(0.0062)
    assert ctl.grid_slice("BTC", 0.0123, 0.00625, True) == pytest.approx(0.0062)


def test_a_hedge_step_that_is_no_multiple_is_left_alone(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path))
    ctl.hl.specs = {**ctl.hl.specs, "BTC": types.SimpleNamespace(step=0.00025)}   # 2.5 primary steps
    assert ctl.pair_step("BTC") == pytest.approx(0.0001)


def test_a_market_the_hedge_leg_does_not_know_keeps_the_primary_step(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path))
    ctl.hl.specs = {k: v for k, v in ctl.hl.specs.items() if k != "BTC"}
    assert ctl.pair_step("BTC") == pytest.approx(0.0001)


# ---------------------------------------------------------------------------------------------- one slice

def test_an_entry_slice_lands_on_the_grid_and_never_adds_more_than_asked(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    assert ctl.grid_slice("BTC", 0.0, 0.00625, False) == pytest.approx(0.006)
    assert ctl.grid_slice("BTC", 0.006, 0.00625, False) == pytest.approx(0.006)
    assert ctl.grid_slice("BTC", -0.006, 0.00625, False) == pytest.approx(0.006)     # a short position: the same
    assert ctl.grid_slice("BTC", 0.036, 0.0015, False) == pytest.approx(0.001)
    assert ctl.grid_slice("BTC", 0.037, 0.0005, False) == 0.0                      # less than a step is left: done
    assert ctl.grid_slice("BTC", 0.0, 0.001, False) == pytest.approx(0.001)          # exactly one step is one step


def test_a_position_off_the_grid_is_brought_back_by_the_next_slice(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    # a partial fill, or a position from before this rule (230.22 XRP): the next slice ends on the grid
    got = ctl.grid_slice("BTC", 0.0033, 0.00625, False)
    assert got == pytest.approx(0.0057) and on_grid(0.0033 + got)
    assert ctl.grid_slice("BTC", 0.0033, 0.0004, False) == 0.0                      # cannot reach the next step


def test_a_reduction_lands_at_or_below_its_target_and_never_past_the_position(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    got = ctl.grid_slice("BTC", 0.037, 0.00625, True)                   # target 0.03075 -> 0.030
    assert got == pytest.approx(0.007) and on_grid(0.037 - got)
    assert 0.0 <= got - 0.00625 < G, "at most one step more than asked"
    got = ctl.grid_slice("BTC", -0.0375, 0.00625, True)                 # off the grid, short
    assert got == pytest.approx(0.0065) and on_grid(0.0375 - got)
    assert ctl.grid_slice("BTC", 0.0375, 0.0375, True) == pytest.approx(0.0375)     # all of it: all of it
    assert ctl.grid_slice("BTC", 0.0003, 0.0001, True) == pytest.approx(0.0003)     # dust under a step: closed whole
    assert ctl.grid_slice("BTC", 0.002, 0.0, True) == 0.0


# ---------------------------------------------------------------------------------------------- the pair

async def enter(ctl, clock, txf, hlf, tx_ex, rounds=60):
    """Fill every resting entry bid until the bot sends no more."""
    quiet = 0
    for _ in range(rounds):
        await step(ctl, clock, txf, hlf, n=2)
        o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
        if o is not None and o.status == "open":
            sell_through(txf, "BTC", o.price - 1.0)
            quiet = 0
        else:
            quiet += 1
            if quiet >= 6 and tx_ex.pos_units("BTC"):
                break
    await step(ctl, clock, txf, hlf, n=8)                   # the last hedge


async def test_the_hedge_matches_the_position_to_the_unit(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    await enter(ctl, clock, txf, hlf, tx_ex)
    held, hedge = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    goal = ctl.goal_units("BTC")
    assert held > 0 and on_grid(held), f"the primary holds {held}: not a size the hedge leg can trade"
    assert hedge == pytest.approx(-held, abs=1e-9), "the hedge is the position, to the unit"
    assert 0.0 <= goal - held < G, "all of the plan that fits the grid"
    assert ctl.naked_usd("BTC") == pytest.approx(0.0, abs=1e-6)


async def test_without_the_grid_the_hedge_stays_a_fraction_short(tmp_path, clock, monkeypatch):
    """The fault itself, with the old sizing put back: this is what the grid is for."""
    monkeypatch.setattr(PairController, "grid_slice",
                        lambda self, sym, cur, size, reduce: self.tx.specs[sym].floor_sz(size))
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    await enter(ctl, clock, txf, hlf, tx_ex)
    held, hedge = tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC")
    assert not on_grid(held) and abs(hedge) < held - 1e-6


async def test_an_exit_closes_both_legs_to_nothing(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=COARSE)
    await enter(ctl, clock, txf, hlf, tx_ex)
    assert tx_ex.pos_units("BTC") > 0
    ctl.exit_all = True
    for _ in range(60):
        await step(ctl, clock, txf, hlf, n=2)
        o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
        if o is not None and o.status == "open":
            assert on_grid(tx_ex.pos_units("BTC") - o.size), "an exit slice leaves a size the hedge can match"
            buy_through(txf, "BTC", o.price + 1.0)
        elif not tx_ex.pos_units("BTC"):
            break
    await step(ctl, clock, txf, hlf, n=8)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-9)
    assert hl_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-9)
