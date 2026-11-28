"""The fixed-direction rule (dn.boost) and the Lighter Robinhood Chain + Core pair it was written for.

Lighter's hedge boost pays 2.5x weekly points on a Robinhood Chain position hedged on Core, in the ONE direction
its table names for the points week. So the direction is given: a listed market is entered in it with no need for
the carry to pay a round trip, held, and left only when the table changes or holding costs more than leaving."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from lbot import config as core
from lbot.envs import EnvError
from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, MarketPlan, Planner
from dn_fixtures import Clock, build_pair, buy_through, make_cfg, tick_all

ROOT = Path(__file__).resolve().parent.parent
H = 3600.0
MIDS = {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0}
EQUAL = {"mode": "equal", "max_weight": 1.0}


@pytest.fixture
def clock():
    return Clock()


def boost_cfg(tmp_path, directions, profile="default", **over):
    over.setdefault("alloc", EQUAL)
    boost = {"directions": directions, **over.pop("boost", {})}
    return make_cfg(tmp_path, profile=profile, boost=boost, **over)


def fb_with(clock, carries: dict[str, float], tau_h: float = 2.0):
    """carry(sym) = hedge funding - primary funding: what LONG primary / short hedge earns, %/h."""
    fb = FundingBook(tau_h, clock)
    for s, c in carries.items():
        fb.update(TX, s, -c / 2)
        fb.update(HEDGE, s, c / 2)
    return fb


def flat(cfg):
    return {s: MarketPlan() for s in cfg["markets"]}


# ------------------------------------------------------------------------------------------------ config and gate

def test_robinhood_chain_plus_core_is_two_exchanges_and_two_books(tmp_path):
    cfg = make_cfg(tmp_path, primary_env="rh", hedge_env="mainnet")
    assert dncfg.primary_venue(cfg) == "lighter" and dncfg.hedge_venue(cfg) == "lighter"
    assert not dncfg.same_book(cfg)                                # the legs can never meet: no cross-account guard
    assert dncfg.primary_real_money(cfg) is True
    assert not dncfg.boost_on(cfg)                                 # the rule is off until directions are given
    dncfg.check_pair_gate(cfg, "paper", False)
    for mode, flag in (("testnet", False), ("live", True)):
        with pytest.raises(EnvError, match="paper only"):
            dncfg.check_pair_gate({**cfg, "live": True}, mode, flag)


def test_a_lighter_primary_hedges_on_lighter_and_never_mixes_real_with_test(tmp_path):
    with pytest.raises(core.ConfigError, match="both be real or both"):
        make_cfg(tmp_path, primary_env="rh", hedge_env="testnet")
    with pytest.raises(core.ConfigError, match="hedges on a Lighter exchange"):
        make_cfg(tmp_path, primary_env="rh", hedge_env="hl")
    make_cfg(tmp_path, primary_env="rh_testnet", hedge_env="testnet")       # the two test exchanges pair up too


def test_the_directions_must_name_listed_markets_and_need_equal_shares(tmp_path):
    with pytest.raises(core.ConfigError, match="alloc.mode equal"):
        make_cfg(tmp_path, boost={"directions": {"BTC": 1}})               # default alloc: carry-weighted
    with pytest.raises(core.ConfigError, match="boost.directions"):
        boost_cfg(tmp_path, {"XMR": 1})                                    # not in `markets`
    for bad in (2, "short", True, 0.5):
        with pytest.raises(core.ConfigError, match="boost.directions"):
            boost_cfg(tmp_path, {"BTC": bad})
    with pytest.raises(core.ConfigError, match="min_carry_pct_h"):
        boost_cfg(tmp_path, {"BTC": 1}, boost={"min_carry_pct_h": 5.0})
    assert dncfg.boost_on(boost_cfg(tmp_path, {"BTC": -1, "ETH": 0}))


def test_the_example_config_is_the_paper_hedge_boost_pair():
    cfg = dncfg.load_dn_config(str(ROOT / "config.dn-lighter-hedge.example.yaml"))
    d = cfg["dn"]
    assert cfg["mode"] == "paper" and not cfg.get("live")
    assert d["primary_env"] == "rh" and d["hedge_env"] == "mainnet"         # points leg + Core hedge
    assert not dncfg.same_book(cfg) and dncfg.boost_on(cfg)
    assert set(d["boost"]["directions"]) <= set(cfg["markets"]) and d["boost"]["min_carry_pct_h"] == 0.0
    assert d["activity"]["weekly_usd"] == 0                                 # nothing here trades for volume
    dncfg.check_pair_gate(cfg, "paper", False)
    with pytest.raises(EnvError, match="paper only"):
        dncfg.check_pair_gate({**cfg, "live": True}, "live", True)


# ------------------------------------------------------------------------------------------------ the planner

def test_the_given_direction_is_entered_with_no_carry_to_pay_for_it(tmp_path, clock):
    zero = {"BTC": 0.0, "ETH": 0.0, "SOL": 0.0}
    plain_cfg = make_cfg(tmp_path, profile="default")                       # the carry rule: nothing pays, nothing held
    new, _, _ = Planner(plain_cfg).plan(flat(plain_cfg), fb_with(clock, zero), 900.0, clock(), None, MIDS)
    assert all(p.dir == 0 for p in new.values())

    cfg = boost_cfg(tmp_path, {"BTC": -1, "ETH": 1})
    pl = Planner(cfg)
    assert pl.boost_on and pl.boost == {"BTC": -1, "ETH": 1}
    new, reasons, _ = pl.plan(flat(cfg), fb_with(clock, zero), 900.0, clock(), None, MIDS)
    assert new["BTC"].dir == -1 and new["BTC"].units < 0                    # short the primary leg
    assert new["ETH"].dir == 1 and new["ETH"].units > 0
    assert new["SOL"].dir == 0 and new["SOL"].usd == 0                      # not in the table: not held
    assert new["BTC"].usd == pytest.approx(300.0) and new["ETH"].usd == pytest.approx(300.0)   # 1/3 each, SOL's unused
    assert any(r.startswith("BTC:enter->S") for r in reasons) and any(r.startswith("ETH:enter->L") for r in reasons)


def test_a_direction_that_pays_funding_away_is_not_entered(tmp_path, clock):
    fb = fb_with(clock, {"BTC": 0.0010})          # long primary earns it, so the given SHORT pays 0.0010 %/h away
    strict = Planner(boost_cfg(tmp_path, {"BTC": -1}))
    assert strict.decide("BTC", MarketPlan(), fb, clock()) == (0, "carry-below-min")
    assert Planner(boost_cfg(tmp_path, {"BTC": 1})).decide("BTC", MarketPlan(), fb, clock()) == (1, "enter")
    loose = Planner(boost_cfg(tmp_path, {"BTC": -1}, boost={"min_carry_pct_h": -0.002}))   # accepts that cost
    assert loose.decide("BTC", MarketPlan(), fb, clock()) == (-1, "enter")
    no_funding = FundingBook(2.0, clock)
    assert strict.decide("BTC", MarketPlan(), no_funding, clock()) == (0, "no-carry")       # never blind


def test_held_while_staying_is_cheaper_than_leaving(tmp_path, clock):
    cfg = boost_cfg(tmp_path, {"BTC": -1})
    pl = Planner(cfg)
    assert pl.boost_exit_level() == pytest.approx(pl.exit_threshold()) and pl.boost_exit_level() < 0
    held = MarketPlan(-1, 300.0, -0.00375, clock() - 10 * H)
    mild = fb_with(clock, {"BTC": -pl.boost_exit_level() / 2})    # the short pays half of what leaving would cost
    assert pl.decide("BTC", held, mild, clock(), below_since=None) == (-1, "hold")
    costly = fb_with(clock, {"BTC": -pl.boost_exit_level() * 3})  # ... three times it
    assert pl.decide("BTC", held, costly, clock(), below_since=clock() - 1 * H) == (-1, "below-unconfirmed")
    assert pl.decide("BTC", held, costly, clock(), below_since=clock() - 5 * H) == (0, "exit")   # flip_confirm_h 4
    fresh = MarketPlan(-1, 300.0, -0.00375, clock() - 1 * H)
    assert pl.decide("BTC", fresh, costly, clock(), below_since=clock() - 5 * H) == (-1, "exit-min-hold")


def test_an_accepted_cost_moves_the_exit_level_down_with_it(tmp_path):
    pl = Planner(boost_cfg(tmp_path, {"BTC": -1}, boost={"min_carry_pct_h": -0.002}))
    assert pl.boost_exit_level() == pytest.approx(-0.002 + pl.exit_threshold())        # one exit's cost under the bar
    picky = Planner(boost_cfg(tmp_path, {"BTC": -1}, boost={"min_carry_pct_h": 0.001}))
    assert picky.boost_exit_level() == pytest.approx(picky.exit_threshold())           # a positive bar: under zero


def test_a_flipped_table_exits_the_old_direction_then_enters_the_new_one(tmp_path, clock):
    cfg = boost_cfg(tmp_path, {"BTC": -1}, carry={"reentry_cooldown_h": 1.0})
    pl = Planner(cfg)
    fb = fb_with(clock, {"BTC": 0.0, "ETH": 0.0, "SOL": 0.0})
    plans = flat(cfg)
    plans["BTC"] = MarketPlan(1, 300.0, 0.00375, clock() - 2 * H)          # last week's direction: long primary
    assert pl.decide("BTC", plans["BTC"], fb, clock()) == (1, "exit-min-hold")          # held 2 h of the 4 h minimum
    clock.advance(3 * H)
    new, reasons, _ = pl.plan(plans, fb, 900.0, clock(), clock(), MIDS)
    assert new["BTC"].dir == 0 and new["BTC"].units == 0
    assert any("the given direction changed" in r for r in reasons)
    assert pl.decide("BTC", new["BTC"], fb, clock()) == (0, "reentry-cooldown")
    clock.advance(1.1 * H)
    again, _, _ = pl.plan(new, fb, 900.0, clock(), clock(), MIDS)
    assert again["BTC"].dir == -1 and again["BTC"].units < 0 and again["BTC"].usd == pytest.approx(300.0)


def test_a_market_taken_off_the_table_is_exited_and_stays_out(tmp_path, clock):
    cfg = boost_cfg(tmp_path, {"BTC": -1})
    pl = Planner(cfg)
    fb = fb_with(clock, {"BTC": 0.0})
    held = MarketPlan(-1, 300.0, -0.00375, clock() - 10 * H)
    assert pl.decide("BTC", held, fb, clock()) == (-1, "hold")
    pl.boost["BTC"] = 0
    assert pl.decide("BTC", held, fb, clock()) == (0, "exit")
    assert pl.decide("BTC", MarketPlan(), fb, clock()) == (0, "not-boosted")


def test_a_trimmed_position_grows_back_on_schedule_without_a_paying_carry(tmp_path, clock):
    cfg = boost_cfg(tmp_path, {"BTC": -1})                                  # turnover daily: regrow once a day
    pl = Planner(cfg)
    fb = fb_with(clock, {"BTC": 0.0, "ETH": 0.0, "SOL": 0.0})
    plans = flat(cfg)
    plans["BTC"] = MarketPlan(-1, 120.0, -0.0015, clock() - 30 * H)        # a deleverage trim left $120 of $300
    same, _, _ = pl.plan(plans, fb, 900.0, clock(), clock() - 2 * H, MIDS)             # rebalanced 2 h ago: not due
    assert same["BTC"].usd == pytest.approx(120.0)
    grown, reasons, rebalanced = pl.plan(plans, fb, 900.0, clock(), clock() - 25 * H, MIDS)
    assert grown["BTC"].dir == -1 and grown["BTC"].usd == pytest.approx(300.0) and rebalanced
    assert any(r.startswith("BTC:resize") for r in reasons)
    paying_away = fb_with(clock, {"BTC": 0.0010, "ETH": 0.0, "SOL": 0.0})             # the short now pays funding
    kept, _, _ = pl.plan(plans, paying_away, 900.0, clock(), clock() - 25 * H, MIDS)
    assert kept["BTC"].usd == pytest.approx(120.0)                         # held, but not grown at a cost


# ------------------------------------------------------------------------------------------------ the controller

async def test_end_to_end_a_given_short_rests_an_ask_and_the_hedge_buys(tmp_path, clock):
    cfg = boost_cfg(tmp_path, {"BTC": -1}, profile="mechanics")
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert not ctl.same_book and ctl.planner.boost_on
    await tick_all(ctl)
    clock.advance(0.5)
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    assert ctl.plans["BTC"].dir == -1 and ctl.plans["ETH"].dir == 0 and ctl.plans["SOL"].dir == 0
    o = tx_ex.order(ctl.work["BTC"])
    assert o is not None and o.is_ask and o.tif == "post_only" and o.tag == "entry"    # SHORT the primary leg
    clock.advance(0.4)
    tx_ex.advance(clock.t)
    buy_through(txf, "BTC", o.price + 1.0)                                  # a stranger lifts our ask
    sold = tx_ex.pos_units("BTC")
    assert sold < 0
    for _ in range(6):
        clock.advance(0.2)
        txf.touch()
        hlf.touch()
        hl_ex.advance(clock.t)
        await tick_all(ctl)
    assert hl_ex.pos_units("BTC") == pytest.approx(-sold)                   # the hedge leg bought it back: flat
    assert ctl.cross_vetoes == 0                                            # two books: the guard never applies


async def test_the_console_changes_the_given_direction(tmp_path, clock):
    from lbot.dn_app import handle
    cfg = boost_cfg(tmp_path, {"BTC": -1}, profile="mechanics")
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    app = SimpleNamespace(ctl=ctl)
    out = await handle(app, "boost btc long")
    assert ctl.planner.boost["BTC"] == 1 and "LONG primary" in out and "restart" in out
    assert (await handle(app, "boost BTC off")).startswith("BTC:") and ctl.planner.boost["BTC"] == 0
    assert "usage" in await handle(app, "boost BTC sideways") and "usage" in await handle(app, "boost BTC")
    assert "unknown market" in await handle(app, "boost XMR short")
    assert "given direction" in await handle(app, "plan")                   # the plan text shows the rule
    plain, *_ = build_pair(tmp_path / "plain", clock)                       # the carry rule: the command says so
    assert "does not run" in await handle(SimpleNamespace(ctl=plain), "boost BTC short")


# ------------------------------------------------------------------------------------------------ funding history

async def test_lighter_funding_history_is_signed_by_who_paid(monkeypatch):
    from lbot import dn_app
    seen = {}

    class FakeRest:
        def __init__(self, base, **kw):
            seen["base"] = base

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, path, params=None):
            seen["path"], seen["params"] = path, params
            return {"fundings": [{"timestamp": 1795881600, "rate": "0.0012", "direction": "long"},
                                 {"timestamp": 1795885203, "rate": "0.0004", "direction": "short"}]}

    monkeypatch.setattr(dn_app, "Rest", FakeRest)
    out = await dn_app.DnApp._lighter_funding_history("rh", 1, 1795800000, 1795890000.0, 24)
    assert out == {1795881600: 0.0012, 1795885200: -0.0004}                 # longs paid: +; shorts paid: -
    assert seen["base"] == "https://api.rh.lighter.xyz" and seen["path"] == "/api/v1/fundings"
    assert seen["params"]["market_id"] == 1 and seen["params"]["resolution"] == "1h"
