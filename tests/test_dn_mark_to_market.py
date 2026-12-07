"""dn.alloc.mark_to_market: a held market counts at the current price, not at the price its plan was written at.

Found in the 72 h paper run of the Lighter hedge-boost pair (3-6 Dec 2026, BTC down 27% at its low): the planner
compared the plan's dollars, fixed when the plan was written, with a cap that follows live equity. In the fall it
went on cutting a 3x pair that was really at 2.4x; after a rally it would have let the pair run past its cap."""
import json
from pathlib import Path

import pytest

from lbot import config as core
from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, MarketPlan, Planner
from dn_fixtures import Clock, build_pair, make_cfg

ROOT = Path(__file__).resolve().parent.parent
H = 3600.0
EQUAL = {"mode": "equal", "max_weight": 1.0}


@pytest.fixture
def clock():
    return Clock()


def one_market(tmp_path, mark, **over):
    """The hedge-boost pair's shape: BTC only, short the primary leg, 3x, $250 a leg."""
    cfg = make_cfg(tmp_path, profile="default", alloc={**EQUAL, "mark_to_market": mark},
                   boost={"directions": {"BTC": -1}}, leverage={"txflow": 3.0, "hedge": 3.0}, **over)
    cfg["markets"] = ["BTC"]
    dncfg.validate_dn(cfg)
    return cfg


def no_carry(clock, syms=("BTC",)):
    fb = FundingBook(2.0, clock)
    for s in syms:
        fb.update(TX, s, 0.0)
        fb.update(HEDGE, s, 0.0)
    return fb


def records(tmp_path, kind):
    out = []
    for f in sorted((tmp_path / "logs" / "dn-test").glob("dn-*.jsonl")):
        out += [r for r in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if r["kind"] == kind]
    return out


# ------------------------------------------------------------------------------------------------ config

def test_it_is_off_by_default_and_on_in_the_hedge_boost_example(tmp_path):
    assert dncfg.default_config()["dn"]["alloc"]["mark_to_market"] is False
    assert not Planner(make_cfg(tmp_path, profile="default")).mark           # every other pair: as before
    cfg = dncfg.load_dn_config(str(ROOT / "config.dn-lighter-hedge.example.yaml"))
    assert cfg["dn"]["alloc"]["mark_to_market"] is True and Planner(cfg).mark
    for bad in ("yes", 1, None):
        with pytest.raises(core.ConfigError, match="mark_to_market"):
            one_market(tmp_path, bad)


# ------------------------------------------------------------------------------------------------ the planner

def test_after_a_fall_a_position_already_under_the_cap_is_not_cut(tmp_path, clock):
    plans = {"BTC": MarketPlan(-1, 320.0, -0.0064, clock() - 10 * H)}       # planned at $50,000
    mids = {"BTC": 40_000.0}                                                # the same units are worth $256 now
    fb = no_carry(clock)
    old, why, _ = Planner(one_market(tmp_path, False)).plan(plans, fb, 300.0, clock(), clock(), mids)
    assert old["BTC"].units == pytest.approx(-0.006) and any(r.startswith("scaled") for r in why)
    assert abs(old["BTC"].units) * 40_000.0 == pytest.approx(240.0)         # cut to 80% of a $300 cap
    new, why, _ = Planner(one_market(tmp_path, True)).plan(plans, fb, 300.0, clock(), clock(), mids)
    assert new["BTC"].units == pytest.approx(-0.0064) and new["BTC"].usd == pytest.approx(256.0)
    assert not any(r.startswith("scaled") for r in why)
    assert new["BTC"].changed_at == plans["BTC"].changed_at                 # nothing changed: the min hold runs on
    assert plans["BTC"].usd == 320.0                                        # the caller's plan is not touched


def test_after_a_rally_the_position_is_brought_back_to_the_cap(tmp_path, clock):
    plans = {"BTC": MarketPlan(-1, 300.0, -0.006, clock() - 10 * H)}        # planned at $50,000
    mids = {"BTC": 60_000.0}                                                # worth $360 now: 20% over a $300 cap
    fb = no_carry(clock)
    old, why, _ = Planner(one_market(tmp_path, False)).plan(plans, fb, 300.0, clock(), clock(), mids)
    assert old["BTC"].units == pytest.approx(-0.006) and not any(r.startswith("scaled") for r in why)
    new, why, _ = Planner(one_market(tmp_path, True)).plan(plans, fb, 300.0, clock(), clock(), mids)
    assert new["BTC"].units == pytest.approx(-0.005) and new["BTC"].usd == pytest.approx(300.0)
    assert any(r.startswith("scaled to cap x0.83") for r in why)
    assert new["BTC"].changed_at == plans["BTC"].changed_at                 # a cut never restarts the min hold


def test_the_daily_regrow_measures_the_gap_at_the_current_price(tmp_path, clock):
    plans = {"BTC": MarketPlan(-1, 320.0, -0.0064, clock() - 30 * H)}       # worth $256 at $40,000
    args = (no_carry(clock), 310.0, clock(), clock() - 25 * H, {"BTC": 40_000.0})    # a rebalance is due
    old, _, grew = Planner(one_market(tmp_path, False)).plan(plans, *args)
    assert old["BTC"].units == pytest.approx(-0.0064) and not grew          # "$320 held of $310": nothing to add
    new, why, grew = Planner(one_market(tmp_path, True)).plan(plans, *args)
    assert grew and any(r == "BTC:resize->$310" for r in why)               # $54 short of the cap: grown back
    assert new["BTC"].usd == pytest.approx(310.0) and new["BTC"].units == pytest.approx(-310.0 / 40_000.0)
    assert new["BTC"].changed_at == clock()
    small, _, grew = Planner(one_market(tmp_path, True)).plan(plans, no_carry(clock), 300.0, clock(),
                                                              clock() - 25 * H, {"BTC": 40_000.0})
    assert not grew and small["BTC"].units == pytest.approx(-0.0064)        # $44 short: under rebalance_min_usd


def test_a_market_without_a_price_keeps_the_dollars_of_its_plan(tmp_path, clock):
    cfg = make_cfg(tmp_path, profile="default", alloc={**EQUAL, "mark_to_market": True},
                   boost={"directions": {"BTC": -1, "ETH": 1}})
    plans = {"BTC": MarketPlan(-1, 300.0, -0.006, clock() - 10 * H),
             "ETH": MarketPlan(1, 300.0, 0.125, clock() - 10 * H), "SOL": MarketPlan()}
    new, _, _ = Planner(cfg).plan(plans, no_carry(clock, ("BTC", "ETH", "SOL")), 900.0, clock(), clock(),
                                  {"BTC": 40_000.0})
    assert new["BTC"].usd == pytest.approx(240.0) and new["ETH"].usd == pytest.approx(300.0)
    assert new["ETH"].units == pytest.approx(0.125) and new["SOL"].dir == 0


# ------------------------------------------------------------------------------------------------ the controller

def held_pair(tmp_path, clock, mark):
    """The two paper accounts after a fall: the short (primary) account at $388, the long (hedge) one at $100, and a
    plan of 0.0064 BTC written at $50,000 with BTC now at $40,000. Cap: 0.95 x 3 x $100 = $285."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path, mark), carry=0.0)
    txf.set("BTC", 39_999.9, 40_000.1)
    hlf.set("BTC", 39_999.5, 40_000.5)
    tx_ex.capital, hl_ex.capital = 388.0, 100.0
    ctl.plans["BTC"] = MarketPlan(-1, 320.0, -0.0064, clock() - 10 * H)
    ctl.last_rebalance = clock()                                           # no regrow due
    assert ctl.total_target_usd() == pytest.approx(285.0)
    return ctl


def test_the_controller_holds_the_cap_at_the_current_price(tmp_path, clock):
    ctl = held_pair(tmp_path, clock, mark=True)
    ctl._plan(clock())
    p = ctl.plans["BTC"]
    assert p.units == pytest.approx(-0.0064) and p.usd == pytest.approx(256.0)   # $256 held of $285: left alone
    assert "tgt S$256" in ctl.status_line()                                # the status shows today's dollars
    assert not records(tmp_path, "plan")


def test_a_cut_back_to_the_cap_is_logged_with_its_own_reason(tmp_path, clock):
    ctl = held_pair(tmp_path, clock, mark=False)                           # the rule as it was: $320 "held" of $285
    ctl.why["BTC"] = "boost: BTC:resize->$542 (carry +0.00000%/h)"         # what its orders said on 5 Dec
    ctl._plan(clock())
    p = ctl.plans["BTC"]
    assert p.units == pytest.approx(-0.0057) and p.usd == pytest.approx(285.0)
    assert ctl.why["BTC"].startswith("boost: scaled to cap x0.89")         # the cut's orders now say why
    rec = records(tmp_path, "plan")
    assert len(rec) == 1 and rec[0]["reasons"] == ["scaled to cap x0.89"]  # ... and the journal has the cut
    assert rec[0]["plans"]["BTC"]["units"] == pytest.approx(-0.0057)
    ctl._plan(clock() + 60.0)                                              # at the cap now: nothing more to say
    assert len(records(tmp_path, "plan")) == 1
