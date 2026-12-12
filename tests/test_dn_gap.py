"""Lighter's HOURLY Hedge boost (from 11 Dec 2026) and what the pair does about it.

The boosted direction of each hour is the one that closes the funding gap between the two exchanges when the hour
ends (lbot/strategies/dn_gap.py). So the pair reads what both exchanges SETTLED for every hour, books its funding at
that, counts each hour as boosted / wrong direction / no gap / flat, and with dn.boost.auto takes each market's
direction from the settled gaps of the last window_h hours: it turns only when the other direction leads by more
than `lead` hours."""
import json
import random
from types import SimpleNamespace

import pytest

from lbot import config as core
from lbot.strategies import dn_config as dncfg
from lbot.strategies import dn_gap
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, MarketPlan, Planner
from lbot.strategies.dn_report import boost_hours
from dn_fixtures import Clock, build_pair, make_cfg, tick_all

H = 3600.0
MIDS = {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0}
EQUAL = {"mode": "equal", "max_weight": 1.0}
HOUR0 = 1_800_000_000 // 3600 * 3600          # the test clock starts on a change of hour


@pytest.fixture
def clock():
    return Clock(float(HOUR0) + 60.0)          # one minute past the hour


def gap_cfg(tmp_path, directions=None, window_h=24, lead=3, settled=True, profile="mechanics", **over):
    """A Robinhood Chain + Core paper pair on the hourly rule (window_h 0: fixed directions, settled funding only)."""
    over.setdefault("alloc", EQUAL)
    boost = {"directions": {"BTC": -1} if directions is None else directions,
             "auto": {"window_h": window_h, "lead": lead}, **over.pop("boost", {})}
    funding = {"settled": settled, **over.pop("funding", {})}
    return make_cfg(tmp_path, profile=profile, primary_env="rh", hedge_env="mainnet", boost=boost, funding=funding,
                    **over)


def feed(ctl, sym, hours: dict, px=80000.0):
    """hours: {hour ts: (primary %/h, hedge %/h)} -> both exchanges' settled records, as dn_app hands them over."""
    ctl.note_settled(TX, sym, {h: (p, px * p / 100.0) for h, (p, _) in hours.items()})
    ctl.note_settled(HEDGE, sym, {h: (q, px * q / 100.0) for h, (_, q) in hours.items()})


def history(last_hour: int, gaps: list[float], base=0.0010) -> dict:
    """Settled hours ending at `last_hour`, oldest first: the primary settles base + gap, the hedge base."""
    n = len(gaps)
    return {last_hour - (n - 1 - i) * 3600: (base + g, base) for i, g in enumerate(gaps)}


def records(ctl, kind):
    out = []
    for f in sorted(ctl.journal.folder.glob("dn-*.jsonl")):
        out += [r for r in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if r.get("kind") == kind]
    return out


def hold(tx_ex, hl_ex, sym, units, hedge_units=None, px=80000.0):
    """Put a position and its hedge on the two paper accounts without trading them."""
    for ex, u in ((tx_ex, units), (hl_ex, -units if hedge_units is None else hedge_units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}} if u else {}})


def fb_with(clock, carries: dict[str, float], tau_h: float = 2.0):
    """carry(sym) = hedge funding - primary funding: what LONG primary / short hedge earns, %/h."""
    fb = FundingBook(tau_h, clock)
    for s, c in carries.items():
        fb.update(TX, s, -c / 2)
        fb.update(HEDGE, s, c / 2)
    return fb


def flat(cfg):
    return {s: MarketPlan() for s in cfg["markets"]}


async def next_hour(ctl, clock, txf, hlf, s=H):
    """The clock moves on (an hour by default) with fresh books, and both loops tick once."""
    clock.advance(s)
    txf.touch()
    hlf.touch()
    await tick_all(ctl)


# ------------------------------------------------------------------------------------------------ the rule itself

def test_the_boosted_direction_closes_the_gap_and_earns_it():
    assert dn_gap.boosted_dir(+0.0004) == -1        # the primary's funding is higher: SHORT primary closes it
    assert dn_gap.boosted_dir(-0.0004) == +1
    assert dn_gap.boosted_dir(0.0) == 0 and dn_gap.boosted_dir(None) == 0 and dn_gap.boosted_dir(1e-12) == 0
    assert dn_gap.classify(-1, 0.0004) == "boosted" and dn_gap.classify(1, 0.0004) == "wrong"
    assert dn_gap.classify(1, -0.0004) == "boosted" and dn_gap.classify(-1, 0.0) == "nogap"
    assert dn_gap.classify(0, 0.0004) == "flat" and dn_gap.classify(-1, None) == "unknown"
    # the boosted direction is the one that is paid the gap: short where longs pay more
    s = dn_gap.score([0.0004, -0.0002, 0.0], [-1, -1, -1], usd=1000.0)
    assert s["boosted"] == 1 and s["wrong"] == 1 and s["nogap"] == 1
    assert s["carry_usd"] == pytest.approx((0.0004 - 0.0002) / 100 * 1000)


def test_a_direction_turns_only_on_a_clear_lead():
    assert dn_gap.majority_dir([1] * 4 + [0] * 20, prev=1, lead=3) == (-1, 4)       # 4 hours ahead: more than 3
    assert dn_gap.majority_dir([1] * 3 + [0] * 21, prev=1, lead=3) == (1, 3)        # 3: not enough, it stays
    assert dn_gap.majority_dir([-1] * 10 + [1] * 6 + [0] * 8, prev=-1, lead=3) == (1, -4)
    assert dn_gap.majority_dir([-1] * 9 + [1] * 6 + [0] * 9, prev=-1, lead=3) == (-1, -3)
    assert dn_gap.majority_dir([0] * 24, prev=0, lead=3) == (0, 0)                  # nothing leads: nothing is held
    assert dn_gap.majority_dir([1] * 24, prev=0, lead=3) == (-1, 24)


def test_replay_is_the_rule_applied_hour_by_hour():
    rng = random.Random(7)
    gaps = [rng.choice([0.0, 0.0, 0.0003, 0.0007, -0.0002, -0.0009]) * (1 if i % 97 < 60 else -1) for i in range(600)]
    out = dn_gap.replay(gaps, start=1, window_h=24, lead=3)
    d = 1
    for i in range(len(gaps)):
        d, _ = dn_gap.majority_dir([dn_gap.gap_sign(g) for g in gaps[max(0, i - 23):i + 1]], d, 3)
        assert out[i] == d
    assert set(out) == {1, -1} and sum(1 for a, b in zip(out, out[1:]) if a != b) < 40    # it turns, and rarely
    # the same history, the same answer: nothing depends on when the bot looked
    assert dn_gap.replay(gaps, 1, 24, 3) == out


def test_following_every_change_of_sign_costs_more_than_the_slow_rule():
    """The reason for the lead: a sign that flips every few hours is not worth a round trip each time."""
    rng = random.Random(3)
    gaps, s = [], 1
    for i in range(24 * 28):
        if rng.random() < 0.15:
            s = -s                                   # the sign changes about every 7 hours ...
        gaps.append(s * 0.0004 * (1.0 if i % (24 * 7) < 24 * 5 else -1.0) if rng.random() < 0.7 else 0.0)
    last = [-1] + [dn_gap.boosted_dir(g) or 0 for g in gaps[:-1]]
    for i in range(1, len(last)):                    # hold the last seen direction through no-gap hours
        last[i] = last[i] or last[i - 1]
    slow = [-1] + dn_gap.replay(gaps, -1, 24, 3)[:-1]
    a, b = dn_gap.score(gaps, last, flip_bps=7.0), dn_gap.score(gaps, slow, flip_bps=7.0)
    assert a["flips"] > 4 * b["flips"]
    assert b["net_usd"] > a["net_usd"]


# ------------------------------------------------------------------------------------------------ config

def test_the_hourly_rule_needs_two_lighter_exchanges_and_listed_markets(tmp_path):
    cfg = gap_cfg(tmp_path)
    assert dncfg.boost_auto(cfg) == (24, 3) and dncfg.settled_feed(cfg) and dncfg.two_lighter_exchanges(cfg)
    fixed = gap_cfg(tmp_path, window_h=0, settled=False)
    assert dncfg.boost_auto(fixed) is None and not dncfg.settled_feed(fixed)
    assert dncfg.settled_feed(gap_cfg(tmp_path, window_h=0, settled=True))          # settled booking alone
    with pytest.raises(core.ConfigError, match="two different"):                    # a TxFlow primary has no such gap
        make_cfg(tmp_path, alloc=EQUAL, boost={"directions": {"BTC": 1}, "auto": {"window_h": 24, "lead": 3}})
    with pytest.raises(core.ConfigError, match="two different"):
        make_cfg(tmp_path, funding={"settled": True})
    with pytest.raises(core.ConfigError, match="two different"):                    # one book: the funding is the same
        make_cfg(tmp_path, primary_env="mainnet", hedge_env="mainnet", alloc=EQUAL,
                 boost={"directions": {"BTC": 1}, "auto": {"window_h": 24, "lead": 3}})
    with pytest.raises(core.ConfigError, match="needs dn.boost.directions"):
        gap_cfg(tmp_path, directions={})
    for w, lead in ((24, 24), (24, -1), (1000, 3), (2.5, 1), (True, 0)):
        with pytest.raises(core.ConfigError, match="boost.auto"):
            gap_cfg(tmp_path, window_h=w, lead=lead)
    with pytest.raises(core.ConfigError, match="settle_wait_s"):
        gap_cfg(tmp_path, funding={"settle_wait_s": 5})


def test_the_example_config_runs_the_hourly_rule_on_settled_funding():
    from pathlib import Path
    cfg = dncfg.load_dn_config(str(Path(__file__).resolve().parent.parent / "config.dn-lighter-hedge.example.yaml"))
    assert dncfg.boost_auto(cfg) == (48, 6) and cfg["dn"]["funding"]["settled"] is True
    assert cfg["mode"] == "paper" and not cfg.get("live") and cfg["dn"]["boost"]["min_carry_pct_h"] == 0.0


# ------------------------------------------------------------------------------------------------ the direction

async def test_the_direction_follows_the_settled_gap(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, {"BTC": 1}), carry=0.0)
    assert ctl.gap_auto == (24, 3) and ctl.planner.boost["BTC"] == 1               # the config's start: LONG primary
    feed(ctl, "BTC", history(HOUR0, [0.0] * 20 + [0.0004] * 4))                     # the primary's funding higher 4 h
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == -1                                           # SHORT primary closes that gap
    assert ctl.gap_hour["BTC"] == HOUR0 and ctl.gap_lead["BTC"] == 4
    (r,) = records(ctl, "boost")
    assert r["old"] == 1 and r["new"] == -1 and r["why"] == "gap" and r["lead"] == 4 and r["window_h"] == 24


async def test_three_hours_ahead_is_not_enough_and_no_gap_hours_do_not_count(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, {"BTC": 1}), carry=0.0)
    feed(ctl, "BTC", history(HOUR0, [0.0] * 21 + [0.0004] * 3))
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == 1 and ctl.gap_lead["BTC"] == 3 and not records(ctl, "boost")


async def test_hours_come_in_one_by_one_and_the_direction_turns_back_only_on_a_lead(tmp_path, clock):
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, {"BTC": -1}), carry=0.0)
    feed(ctl, "BTC", history(HOUR0, [0.0005] * 24))                                 # a day of the primary higher
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == -1 and ctl.gap_lead["BTC"] == 24
    turned_at = None
    for i in range(1, 30):                                                          # then the gap turns round
        feed(ctl, "BTC", {HOUR0 + i * 3600: (0.0006, 0.0010)})
        await next_hour(ctl, clock, txf, hlf)
        if ctl.planner.boost["BTC"] == 1 and turned_at is None:
            turned_at = i
    # 24 for, then each new hour takes one away and adds one against: the lead is 24 - 2i, under -3 from hour 14
    assert turned_at == 14 and ctl.gap_lead["BTC"] == -24


async def test_a_bot_that_was_down_decides_as_if_it_had_been_running(tmp_path, clock):
    """Two days of history in one read give the same direction as the same hours read one at a time."""
    rng = random.Random(11)
    gaps = [rng.choice([0.0, 0.0004, 0.0004, -0.0003]) * (1 if i < 30 else -1) for i in range(72)]
    hist = history(HOUR0, gaps)
    one, *_ = build_pair(tmp_path / "a", clock, gap_cfg(tmp_path / "a", {"BTC": 1}), carry=0.0)
    feed(one, "BTC", hist)
    await tick_all(one)
    step, *_ = build_pair(tmp_path / "b", clock, gap_cfg(tmp_path / "b", {"BTC": 1}), carry=0.0)
    for h in sorted(hist):
        feed(step, "BTC", {h: hist[h]})
        step._settle(clock())
    assert one.planner.boost["BTC"] == step.planner.boost["BTC"] == dn_gap.replay(gaps, 1, 24, 3)[-1]
    assert one.gap_lead["BTC"] == step.gap_lead["BTC"]


async def test_an_hour_only_one_exchange_has_settled_waits_for_the_other(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, {"BTC": 1}), carry=0.0)
    hist = history(HOUR0, [0.0004] * 6)
    ctl.note_settled(TX, "BTC", {h: (p, 0.0) for h, (p, _) in hist.items()})
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == 1 and "BTC" not in ctl.gap_hour
    ctl.note_settled(HEDGE, "BTC", {h: (q, 0.0) for h, (_, q) in hist.items()})
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == -1 and ctl.gap_hour["BTC"] == HOUR0


async def test_the_direction_and_its_hour_survive_a_restart(tmp_path, clock):
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    feed(ctl, "BTC", history(HOUR0, [0.0004] * 24))
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == -1
    again, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)                         # the config still says LONG
    assert again.planner.boost["BTC"] == -1 and again.gap_hour["BTC"] == HOUR0 and again.gap_lead["BTC"] == 24
    feed(again, "BTC", history(HOUR0, [0.0004] * 24))                               # the same hours again: no news
    await tick_all(again)
    assert not records(again, "boost")[1:]                                          # one change in the journal, not two


async def test_a_direction_set_on_the_console_is_left_alone_until_auto(tmp_path, clock):
    from lbot.dn_app import handle
    ctl, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, {"BTC": 1}), carry=0.0)
    app = SimpleNamespace(ctl=ctl)
    out = await handle(app, "boost BTC long")
    assert "leaves it alone" in out and "BTC" in ctl.boost_manual
    feed(ctl, "BTC", history(HOUR0, [0.0004] * 24))
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == 1                                            # the rule would say short
    assert "hourly rule" in await handle(app, "boost BTC auto")
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == -1 and "BTC" not in ctl.boost_manual
    assert "usage" in await handle(app, "boost BTC sideways")
    text = await handle(app, "plan")
    assert "hourly rule (dn.boost.auto)" in text and "lead +24 h" in text
    fixed, *_ = build_pair(tmp_path / "fixed", clock, gap_cfg(tmp_path / "fixed", window_h=0), carry=0.0)
    assert "does not run the hourly rule" in await handle(SimpleNamespace(ctl=fixed), "boost BTC auto")


async def test_a_direction_set_on_the_console_stays_set_across_a_restart(tmp_path, clock):
    """A week-long run restarts by itself (a crash, the app, a reboot): what the owner set must not come undone."""
    from lbot.dn_app import handle
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    await handle(SimpleNamespace(ctl=ctl), "boost BTC short")              # no settled hour read yet
    again, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)                # the config still says LONG
    assert again.planner.boost["BTC"] == -1 and again.boost_manual == {"BTC"}
    feed(again, "BTC", history(HOUR0, [-0.0004] * 24))                     # the rule would say long
    await tick_all(again)
    assert again.planner.boost["BTC"] == -1 and "set on the console" in again.plan_text()
    await handle(SimpleNamespace(ctl=again), "boost BTC auto")
    third, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert third.boost_manual == set()                                     # handed back, and that is saved too
    feed(third, "BTC", history(HOUR0, [-0.0004] * 24))
    await tick_all(third)
    assert third.planner.boost["BTC"] == 1


# ------------------------------------------------------------------------------------------------ the planner

def test_a_turned_direction_is_left_and_entered_the_other_way_without_the_cooldown(tmp_path, clock):
    cfg = gap_cfg(tmp_path, {"BTC": -1}, profile="default", carry={"reentry_cooldown_h": 12.0})
    pl = Planner(cfg)
    fb = fb_with(clock, {"BTC": 0.0, "ETH": 0.0, "SOL": 0.0})
    plans = flat(cfg)
    plans["BTC"] = MarketPlan(-1, 300.0, -0.00375, clock() - 10 * H)
    pl.boost["BTC"] = 1                                                     # the hourly rule turned it round
    out, reasons, _ = pl.plan(plans, fb, 900.0, clock(), clock(), MIDS)
    assert out["BTC"].dir == 0 and any("the given direction changed" in r for r in reasons)
    clock.advance(60.0)
    back, reasons, _ = pl.plan(out, fb, 900.0, clock(), clock(), MIDS)
    assert back["BTC"].dir == 1 and back["BTC"].units > 0                   # a minute later, not 12 hours later
    # an exit for any other reason still waits for the cooldown
    pl2 = Planner(cfg)
    gone = flat(cfg)
    gone["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 1 * H)
    assert pl2.decide("BTC", gone["BTC"], fb, clock()) == (0, "reentry-cooldown")


def test_a_fresh_position_is_not_turned_before_the_min_hold(tmp_path, clock):
    pl = Planner(gap_cfg(tmp_path, {"BTC": -1}, profile="default"))
    fb = fb_with(clock, {"BTC": 0.0})
    pl.boost["BTC"] = 1
    young = MarketPlan(-1, 300.0, -0.00375, clock() - 1 * H)
    assert pl.decide("BTC", young, fb, clock()) == (-1, "exit-min-hold")    # positions are held for hours
    assert pl.decide("BTC", MarketPlan(-1, 300.0, -0.00375, clock() - 5 * H), fb, clock()) == (0, "exit")


def test_no_turn_while_no_entry_is_allowed(tmp_path, clock):
    """The cost budget is spent (hold-only): leaving for a turned direction would end the position with no way
    back in. It stays, unboosted, unless holding it costs more than leaving."""
    cfg = gap_cfg(tmp_path, {"BTC": -1}, profile="default")
    pl = Planner(cfg)
    fb = fb_with(clock, {"BTC": 0.0, "ETH": 0.0, "SOL": 0.0})
    plans = flat(cfg)
    plans["BTC"] = MarketPlan(-1, 300.0, -0.00375, clock() - 10 * H)
    pl.boost["BTC"] = 1
    out, _, _ = pl.plan(plans, fb, 900.0, clock(), clock(), MIDS, hold_only=True)
    assert out["BTC"].dir == -1 and out["BTC"].units == pytest.approx(-0.00375)
    assert pl.decide("BTC", plans["BTC"], fb, clock(), hold_only=True) == (-1, "turn-waits-hold-only")
    costly = fb_with(clock, {"BTC": -pl.boost_exit_level() * 3})            # the short now pays funding away
    assert pl.decide("BTC", plans["BTC"], costly, clock(), below_since=clock() - 7 * H, hold_only=True) == (0, "exit")
    pl.boost["BTC"] = 0                                                     # taken off altogether: out, as before
    assert pl.decide("BTC", plans["BTC"], fb, clock(), hold_only=True) == (0, "exit")


# ------------------------------------------------------------------------------------------------ settled funding

async def test_funding_is_booked_at_what_the_exchanges_settled(tmp_path, clock):
    """11 Dec 07:00: the bot had polled +0.0006 %/h on the primary before the hour; both exchanges settled +0.0007."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    ctl.fb.update(TX, "BTC", 0.0006)
    ctl.fb.update(HEDGE, "BTC", 0.0007)
    await tick_all(ctl)                                                     # the funding hour is now known
    clock.advance(H)                                                        # ... and the hour changes
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    nxt = HOUR0 + 3600
    assert not records(ctl, "funding") and nxt in ctl._fund_pending         # nothing booked on the polled rate
    feed(ctl, "BTC", {nxt: (0.0007, 0.0007)})
    await tick_all(ctl)
    recs = records(ctl, "funding")
    assert {r["leg"]: r["rate_pct_h"] for r in recs} == {TX: 0.0007, HEDGE: 0.0007}
    assert all(r["settled"] and r["hour"] == nxt for r in recs)
    pay = 0.015 * 80000.0 * 0.0007 / 100.0                                  # the short is paid, the long pays
    assert ctl.ledger.funding_tx == pytest.approx(pay) and ctl.ledger.funding_hl == pytest.approx(-pay)
    assert ctl.tx.funding_paid == pytest.approx(pay) and ctl.hl.funding_paid == pytest.approx(-pay)
    assert not ctl._fund_pending                                            # ETH and SOL: not held, not noted
    await tick_all(ctl)
    assert len(records(ctl, "funding")) == 2                                # once


async def test_a_settled_record_without_its_value_is_booked_at_the_rate_times_our_price(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    await next_hour(ctl, clock, txf, hlf)
    nxt = HOUR0 + 3600
    mids = ctl._fund_pending[nxt]["m"]["BTC"]["mid"]
    ctl.note_settled(TX, "BTC", {nxt: (0.0010, 0.0)})                       # the rate, but no `value`
    ctl.note_settled(HEDGE, "BTC", {nxt: (0.0, 0.0)})                       # nothing was paid on this one
    await tick_all(ctl)
    recs = {r["leg"]: r for r in records(ctl, "funding")}
    assert recs[TX]["usd"] == pytest.approx(0.015 * mids[0] * 0.0010 / 100.0, abs=1e-6) and recs[TX]["settled"]
    assert recs[HEDGE]["usd"] == 0.0 and recs[HEDGE]["rate_pct_h"] == 0.0


async def test_without_a_settled_record_the_polled_rate_is_booked_after_the_wait(tmp_path, clock):
    cfg = gap_cfg(tmp_path, window_h=0, funding={"settle_wait_s": 60.0, "stale_s": 7200.0})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    clock.advance(H - 30.0)
    ctl.fb.update(TX, "BTC", 0.0006)
    ctl.fb.update(HEDGE, "BTC", 0.0010)
    clock.advance(30.0)
    for f in (txf, hlf):
        f.touch()
    await tick_all(ctl)
    clock.advance(30.0)
    await tick_all(ctl)
    assert not records(ctl, "funding")                                      # still waiting for the record
    clock.advance(40.0)
    for f in (txf, hlf):
        f.touch()
    await tick_all(ctl)
    recs = {r["leg"]: r for r in records(ctl, "funding")}
    assert recs[TX]["rate_pct_h"] == 0.0006 and recs[HEDGE]["rate_pct_h"] == 0.0010
    assert not recs[TX]["settled"] and not recs[HEDGE]["settled"]
    (g,) = records(ctl, "gap")
    assert g["result"] == "unknown" and g["gap_pct_h"] is None              # an hour with no settled gap is not scored
    assert ctl.ledger.boosted_h + ctl.ledger.wrong_h + ctl.ledger.nogap_h + ctl.ledger.flat_h == 0


async def test_hours_a_paper_bot_was_down_for_are_booked_when_it_is_back(tmp_path, clock):
    cfg = gap_cfg(tmp_path, window_h=0)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    ctl.save_state()
    clock.advance(3 * H + 600.0)                                            # down over three changes of hour
    back, txf, hlf, tx_ex2, hl_ex2 = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert back.resumed and back.tx.exchange.pos_units("BTC") == pytest.approx(-0.015)
    await tick_all(back)
    hours = [HOUR0 + k * 3600 for k in (1, 2, 3)]
    assert sorted(back._fund_pending) == hours
    assert all(back._fund_pending[h]["m"]["BTC"]["mid"] == [None, None] for h in hours)   # today's price is not theirs
    feed(back, "BTC", {h: (0.0010, 0.0004) for h in hours}, px=79000.0)
    await tick_all(back)
    recs = records(back, "funding")
    assert len(recs) == 6 and {r["hour"] for r in recs} == set(hours) and all(r["settled"] for r in recs)
    one = 0.015 * 79000.0 / 100.0                                           # the exchange's own mark, not ours
    assert back.ledger.funding_tx == pytest.approx(3 * one * 0.0010)
    assert back.ledger.funding_hl == pytest.approx(-3 * one * 0.0004)
    assert back.ledger.boosted_h == 3 and back.ledger.boosted_usd_h == pytest.approx(3 * 0.015 * 79000.0)


async def test_an_hour_noted_before_a_restart_keeps_the_positions_noted_with_it(tmp_path, clock):
    cfg = gap_cfg(tmp_path, window_h=0)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    clock.advance(H)
    for f in (txf, hlf):
        f.touch()
    await tick_all(ctl)                                                     # the hour ended with 0.015 short
    hold(tx_ex, hl_ex, "BTC", -0.010)                                  # ... then the position changed
    ctl.save_state()
    clock.advance(50.0)
    back, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)                  # ... and the bot was restarted
    nxt = HOUR0 + 3600
    assert back._fund_pending[nxt]["m"]["BTC"]["u"] == [pytest.approx(-0.015), pytest.approx(0.015)]
    feed(back, "BTC", {nxt: (0.0010, 0.0010)})
    await tick_all(back)
    assert {r["units"] for r in records(back, "funding")} == {-0.015, 0.015}


async def test_an_unreadable_note_never_costs_the_saved_run(tmp_path, clock):
    cfg = gap_cfg(tmp_path, window_h=0)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    ctl.save_state()
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    d["fund_pending"] = {"not-an-hour": {"m": {"BTC": {"u": "?"}}}}
    d["boost"] = {"dirs": {"BTC": "sideways"}}
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    back, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert back.resumed and not back.load_error and back.tx.exchange.pos_units("BTC") == pytest.approx(-0.015)
    assert back._fund_pending == {}


async def test_the_old_booking_stays_when_settled_funding_is_off(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, settled=False), carry=0.0)
    assert ctl.settle_on and not ctl.fund_settled                           # the hourly rule alone: scored, not booked
    hold(tx_ex, hl_ex, "BTC", -0.015)
    ctl.fb.update(TX, "BTC", 0.0006)
    ctl.fb.update(HEDGE, "BTC", 0.0007)
    await tick_all(ctl)
    clock.advance(H)
    for f in (txf, hlf):
        f.touch()
    ctl.fb.update(TX, "BTC", 0.0006)
    ctl.fb.update(HEDGE, "BTC", 0.0007)
    await tick_all(ctl)
    recs = records(ctl, "funding")
    assert len(recs) == 2 and all("settled" not in r for r in recs)         # at the polled rate, at once
    feed(ctl, "BTC", {HOUR0 + 3600: (0.0007, 0.0007)})
    await tick_all(ctl)
    assert len(records(ctl, "funding")) == 2 and ctl.ledger.nogap_h == 1    # the hour is still scored


# ------------------------------------------------------------------------------------------------ the hours

async def test_each_hour_is_scored_by_what_was_held_when_it_ended(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    await tick_all(ctl)
    plan = [(-0.015, (0.0010, 0.0004), "boosted"),       # short primary, the primary's funding higher
            (-0.015, (0.0004, 0.0010), "wrong"),         # the gap the other way round
            (-0.015, (0.0007, 0.0007), "nogap"),         # both settled the same
            (0.0, (0.0010, 0.0004), "flat"),             # nothing held
            (0.015, (0.0004, 0.0010), "boosted")]        # long primary, the hedge's funding higher
    for i, (units, rates, want) in enumerate(plan, start=1):
        hold(tx_ex, hl_ex, "BTC", units)
        clock.advance(H)
        for f in (txf, hlf):
            f.touch()
        await tick_all(ctl)
        feed(ctl, "BTC", {HOUR0 + i * 3600: rates})
        await tick_all(ctl)
    L = ctl.ledger
    assert (L.boosted_h, L.wrong_h, L.nogap_h, L.flat_h, L.underhedged_h) == (2, 1, 1, 1, 0)
    assert L.boosted_usd_h == pytest.approx(2 * 0.015 * 80000.05, rel=1e-4)
    assert L.held_usd_h == pytest.approx(4 * 0.015 * 80000.05, rel=1e-4)
    assert L.as_dict()["boosted_share"] == pytest.approx(0.4)
    got = [r for r in records(ctl, "gap") if r["sym"] == "BTC"]
    assert [r["result"] for r in got] == [w for _, _, w in plan]
    assert got[0]["gap_pct_h"] == pytest.approx(0.0006) and got[0]["held"] == -1 and got[0]["covered"]
    assert "boost h 2/1/1/1" in ctl.status_line()
    rep = boost_hours(records(ctl, "gap"))
    assert rep["by_market"] == {"BTC": {"hours": 5, "boosted": 2, "wrong": 1, "nogap": 1, "flat": 1, "unknown": 0}}
    assert rep["strict"] == pytest.approx(2 / 5) and rep["lenient"] == pytest.approx(3 / 5)   # ETH, SOL: not in
    #                                                                         dn.boost.directions, so not counted


async def test_a_hedge_smaller_than_the_position_is_counted(tmp_path, clock):
    """The full boost needs a hedge "of the same size or larger": an hour that ends with less is counted apart."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    await tick_all(ctl)
    hold(tx_ex, hl_ex, "BTC", -0.015, hedge_units=0.0149)                   # $8 short of the position: under the
    await next_hour(ctl, clock, txf, hlf)                                   # hedge venue's $10 minimum order
    feed(ctl, "BTC", {HOUR0 + 3600: (0.0010, 0.0004)})
    await tick_all(ctl)
    (g,) = records(ctl, "gap")
    assert g["result"] == "boosted" and not g["covered"] and g["hedge_ratio"] == pytest.approx(0.0149 / 0.015, rel=1e-5)
    assert ctl.ledger.underhedged_h == 1 and g["covered_usd"] is False


async def test_a_hedge_of_the_same_units_can_be_worth_less_in_dollars(tmp_path, clock):
    """The rule's example counts dollars. The same units on both legs are worth a little less on the exchange with
    the lower price: journalled apart, so a run shows how often (what Lighter makes of it is not published)."""
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    await tick_all(ctl)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await next_hour(ctl, clock, txf, hlf)
    mid_tx, mid_hl = ctl._fund_pending[HOUR0 + 3600]["m"]["BTC"]["mid"]
    feed(ctl, "BTC", {HOUR0 + 3600: (0.0010, 0.0004)})
    await tick_all(ctl)
    (g,) = records(ctl, "gap")
    assert g["covered"] and g["hedge_ratio"] == 1.0 and g["hedge_usd"] == pytest.approx(0.015 * mid_hl, abs=0.01)
    assert g["covered_usd"] is (mid_hl >= mid_tx) and ctl.ledger.underhedged_h == 0
    rep = boost_hours([g, {**g, "hour": g["hour"] + 3600, "covered_usd": False}, {**g, "hour": 1, "covered_usd": None}])
    assert rep["underhedged"] == 0 and rep["short_usd"] == (2 if g["covered_usd"] is False else 1)


def test_the_report_counts_a_market_hour_once():
    recs = [{"kind": "gap", "sym": "BTC", "hour": 1, "result": "boosted", "held": -1, "covered": True},
            {"kind": "gap", "sym": "BTC", "hour": 1, "result": "boosted", "held": -1, "covered": True},   # a restart
            {"kind": "gap", "sym": "BTC", "hour": 2, "result": "nogap", "held": -1, "covered": False},
            {"kind": "gap", "sym": "BTC", "hour": 3, "result": "unknown", "held": -1, "covered": True}]
    b = boost_hours(recs)
    assert b["hours"] == 3 and b["boosted"] == 1 and b["nogap"] == 1 and b["unknown"] == 1 and b["underhedged"] == 1
    assert b["short_usd"] == 0
    assert b["strict"] == pytest.approx(0.5) and b["lenient"] == pytest.approx(1.0)
    assert boost_hours([])["strict"] is None


def test_the_report_gives_the_least_covered_hour():
    base = {"kind": "gap", "sym": "XRP", "result": "boosted", "held": -1}
    recs = [{**base, "hour": 1, "usd": 356.00, "hedge_usd": 356.01, "hedge_ratio": 1.0, "covered": True, "covered_usd": True},
            {**base, "hour": 2, "usd": 179.32, "hedge_usd": 179.15, "hedge_ratio": 0.999044, "covered": False, "covered_usd": False},
            {**base, "hour": 3, "usd": 356.00, "hedge_usd": 355.97, "hedge_ratio": 1.0, "covered": True, "covered_usd": False},
            {**base, "hour": 4, "result": "flat", "held": 0, "usd": 0.0, "hedge_usd": None, "hedge_ratio": None}]
    b = boost_hours(recs)
    assert b["cover_units"] == pytest.approx(0.999044) and b["cover_usd"] == pytest.approx(179.15 / 179.32)
    assert b["underhedged"] == 1 and b["short_usd"] == 1
    flat = boost_hours([recs[3]])
    assert flat["cover_units"] is None and flat["cover_usd"] is None
    old = boost_hours([{**base, "hour": 5, "covered": True}])          # a record from before these fields existed
    assert old["cover_units"] is None and old["cover_usd"] is None


# ------------------------------------------------------------------------------------------------ end to end

async def test_end_to_end_a_turned_direction_is_traded_round(tmp_path, clock):
    """The settled gap turns against a held short: the pair leaves it past the min hold and comes back long."""
    cfg = gap_cfg(tmp_path, {"BTC": -1}, turnover="active", carry={"reentry_cooldown_h": 12.0})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.0125)
    ctl.plans["BTC"] = MarketPlan(-1, 1000.0, -0.0125, clock() - 5 * H)
    feed(ctl, "BTC", history(HOUR0, [-0.0004] * 24))                        # a day of the hedge's funding higher
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == 1 and ctl.plans["BTC"].dir == 0      # left ...
    assert ctl.goal_units("BTC") == 0.0
    clock.advance(1.5)
    for f in (txf, hlf):
        f.touch()
    hold(tx_ex, hl_ex, "BTC", 0.0)                                     # (the close itself is another test's job)
    await tick_all(ctl)
    assert ctl.plans["BTC"].dir == 1 and ctl.goal_units("BTC") > 0          # ... and back in the other way round


# ------------------------------------------------------------------------------------------------ the app's reads

class FakeRest:
    """Stands in for both exchanges' /api/v1/fundings: `book[base url][market id]` is a list of raw records."""
    book: dict = {}
    calls: list = []

    def __init__(self, base, **kw):
        self.base = base

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, path, params=None):
        FakeRest.calls.append((self.base, params["market_id"], params["start_timestamp"], params["count_back"]))
        rows = FakeRest.book.get(self.base, {}).get(params["market_id"], [])
        return {"fundings": [r for r in rows if int(r["timestamp"]) >= params["start_timestamp"]]}


def raw(ts, rate, px=80000.0):
    return {"timestamp": ts, "rate": f"{abs(rate):.4f}", "value": f"{abs(rate) * px / 100:.8f}",
            "direction": "long" if rate >= 0 else "short"}


@pytest.fixture
def app(tmp_path, clock, monkeypatch):
    from lbot import dn_app
    monkeypatch.setattr(dn_app, "Rest", FakeRest)
    monkeypatch.setattr(dn_app, "SETTLED_PAUSE_S", 0.0)
    FakeRest.book, FakeRest.calls = {}, []
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    a = dn_app.DnApp.__new__(dn_app.DnApp)
    a.cfg, a.ctl, a.tx_feed, a.hl_feed = cfg, ctl, txf, hlf
    return a


async def test_the_first_read_goes_back_a_window_and_a_week_then_a_few_hours(app, clock):
    rh, core_ = "https://api.rh.lighter.xyz", "https://mainnet.zklighter.elliot.ai"
    ids = {s: (app.tx_feed.specs[s].market_id, app.hl_feed.specs[s].market_id) for s in app.cfg["markets"]}
    hours = [HOUR0 - k * 3600 for k in range(200, -1, -1)]
    FakeRest.book = {rh: {ids[s][0]: [raw(h, 0.0012) for h in hours] for s in ids},
                     core_: {ids[s][1]: [raw(h, 0.0008) for h in hours] for s in ids}}
    assert app._settled_depth(HOUR0) == 24 + 168 + 2
    assert await app._read_settled(HOUR0, app._settled_depth(HOUR0)) is True
    assert len(FakeRest.calls) == 2 * len(ids) and {c[0] for c in FakeRest.calls} == {rh, core_}
    assert all(c[2] == HOUR0 - 194 * 3600 and c[3] == 196 for c in FakeRest.calls)
    await tick_all(app.ctl)
    assert app.ctl.planner.boost["BTC"] == -1 and app.ctl.gap_lead["BTC"] == 24     # the primary's funding higher
    assert app.ctl.settled[(TX, "BTC")][HOUR0] == (0.0012, pytest.approx(0.96))
    assert app._settled_depth(HOUR0 + 3600) == 6                            # an hour later: a few hours are enough
    assert app._settled_depth(HOUR0 + 9 * 3600) == 12                       # after a night's sleep: all of it
    assert await app._read_settled(HOUR0 + 3600, 6) is False                # that hour is not settled yet
    for base, col in ((rh, 0), (core_, 1)):
        for s in ids:
            FakeRest.book[base][ids[s][col]].append(raw(HOUR0 + 3600, 0.0009))
    assert await app._read_settled(HOUR0 + 3600, 6) is True


async def test_the_first_read_of_a_run_that_continues_covers_the_hours_it_was_down(app, clock):
    assert app._settled_depth(HOUR0) == 24 + 168 + 2
    app.ctl._funding_hour = HOUR0 // 3600 - 300                             # restored: down for 300 hours
    # 13 Dec audit 5, gap-1: and the rule's window (24 h) before the first of them, which is counted over it
    assert app._settled_depth(HOUR0) == 300 + 24 + 2
    app.ctl._funding_hour = HOUR0 // 3600 - 5000
    assert app._settled_depth(HOUR0) == 750                                 # one page of the history, at most


async def test_a_record_stamped_a_few_seconds_off_the_hour_is_that_hour(app, clock):
    from lbot import dn_app
    FakeRest.book = {"https://api.rh.lighter.xyz": {7: [raw(HOUR0 + 3, -0.0005, px=100.0)]}}
    rows = await dn_app.DnApp._lighter_funding_rows("rh", 7, HOUR0 - 3600, clock(), 6)
    assert rows == {HOUR0: (-0.0005, pytest.approx(-0.0005))}               # shorts paid: both negative
    assert await dn_app.DnApp._lighter_funding_history("rh", 7, HOUR0 - 3600, clock(), 6) == {HOUR0: -0.0005}
