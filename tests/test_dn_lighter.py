"""Lighter-RH as the hedge venue, per-leg leverage, auto-deleverage, the collateral alert, the activity floor, the
request budget, key hygiene, and the audit-4 regressions (H1, M1a, M2, L1, L3-L6, L9, M3)."""
import json
import re
from pathlib import Path

import pytest

from lbot.envs import EnvError
from lbot.marketdata import Trade
from lbot.markets import MarketSpec
from lbot.orders import Place
from lbot.ratelimit import SlidingWindow
from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import (HEDGE, TX, FundingBook, Leg, MarketPlan, MoveTracker, Planner,
                                           epoch_start)
from dn_fixtures import Clock, build_pair, make_cfg, sell_through, step, tick_all

ROOT = Path(__file__).resolve().parents[1]
H = 3600.0


@pytest.fixture
def clock():
    return Clock()


def records(tmp_path, kind=None):
    out = []
    for f in sorted((tmp_path / "logs" / "dn-test").glob("dn-*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if kind is None or r["kind"] == kind:
                out.append(r)
    return out


async def open_btc(ctl, clock, txf, hlf):
    await step(ctl, clock, txf, hlf)
    clock.advance(0.4)
    ctl.tx.exchange.advance(clock.t)
    sell_through(txf, "BTC", 79999.0)
    await step(ctl, clock, txf, hlf, s=0.5, n=3)                     # hedged
    assert ctl.tx.exchange.pos_units("BTC") > 0 and abs(ctl.naked_usd("BTC")) < 15


# ---------------------------------------------------------------- auto-deleverage

async def test_deleverage_urgent_trims_both_legs_with_iocs_and_stays_neutral(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    tx0, n0 = tx_ex.pos_units("BTC"), abs(hl_ex.pos_units("BTC")) * hlf.books["BTC"].mid

    def fake_ld(s):                                   # 1% to liquidation at the start size, maintenance ~ size
        u = hl_ex.pos_units(s)
        if s != "BTC" or not u:
            return None
        n, eq = abs(u) * hlf.books[s].mid, ctl.hl.equity()
        return (eq - (eq - 0.01 * n0) * n / n0) / n * 100.0
    hl_ex.liq_distance_pct = fake_ld
    await step(ctl, clock, txf, hlf, s=0.5)
    assert ctl.delever and ctl.delever["urgent"]                     # 1% vs T 3% (cold): far under 0.6 x T
    assert "delever" in ctl.entry_blockers("ETH", 0.01)
    await step(ctl, clock, txf, hlf, s=0.5, n=8)
    assert tx_ex.pos_units("BTC") == pytest.approx(tx0 * 0.95, abs=ctl.tx.specs["BTC"].step)
    assert abs(ctl.naked_usd("BTC")) < 15                            # the hedge followed: never one leg alone
    assert ctl.delever is None
    L = ctl.ledger
    assert L.delever_events == 1 and L.delever_taker_events == 1 and L.worst_liq_hl == pytest.approx(1.0, abs=0.05)
    kinds = [r["kind"] for r in records(tmp_path)]
    assert "delever" in kinds and "delever_done" in kinds
    unwinds = [r for r in records(tmp_path, "order") if r["tag"] == "unwind"]
    assert unwinds and all(r["why"].startswith("delever") for r in unwinds)


async def test_deleverage_goes_maker_first_then_taker_if_it_keeps_shrinking(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await open_btc(ctl, clock, txf, hlf)
    hl_ex.liq_distance_pct = lambda s: 2.4 if s == "BTC" and hl_ex.pos_units(s) else None   # 0.8 x T
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    assert ctl.delever and not ctl.delever["urgent"]
    o = tx_ex.order(ctl.work["BTC"])
    assert o is not None and o.is_ask and o.reduce_only and o.tif == "post_only"      # a maker trim
    assert not [r for r in records(tmp_path, "order") if r["tag"] == "unwind"]
    await step(ctl, clock, txf, hlf, s=5.0, n=25)                    # 125 s > maker_wait_s, still under T
    assert ctl.ledger.delever_taker_events >= 1
    assert "delever_urgent" in [r["kind"] for r in records(tmp_path)]


def test_threshold_follows_the_realised_one_hour_move(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock)
    assert ctl.threshold_pct("BTC") == pytest.approx(3.0)            # cold: 3 x default 1% move
    for i in range(20):                                              # 100 -> 101 over 20 minutes
        ctl.moves.observe("SOL", 100.0 + i / 19)
        clock.advance(60)
    assert ctl.threshold_pct("SOL") == pytest.approx(3 * 1.0 / 100.5 * 100, rel=0.01)
    m = MoveTracker(clock)
    for i in range(20):
        m.observe("X", 100.0 + (0.05 if i % 2 else 0.0))
        clock.advance(60)
    assert m.range_pct("X") == pytest.approx(0.05, rel=0.01)       # 3 x 0.05% < min_pct: T floors at 1.5%


def test_entries_stop_at_the_liquidation_headroom(tmp_path, clock):
    cfg = make_cfg(tmp_path, profile="default", leverage={"txflow": 20.0, "hedge": 20.0})
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    tx_ex.pos_units = lambda s: 0.055 if s == "BTC" else 0.0        # ~$4,400 on $250: 17.6x
    tx_ex.liq_distance_pct = lambda s: 4.0 if s == "BTC" else None
    assert "liq-headroom" in ctl.entry_blockers("BTC", 0.0025)      # 3.8% after the order < 1.5 x T (4.5%)
    assert "liq-headroom" not in ctl.entry_blockers("ETH", 0.08)


# ---------------------------------------------------------------- collateral alert

def test_collateral_alert_says_how_much_to_move_where_then_clears(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock)
    ctl.tx.gross = lambda m: 2700.0
    ctl.hl.gross = lambda m: 2700.0
    ctl.tx.funding_paid, ctl.hl.funding_paid = 400.0, -150.0        # equity 1,400 / 850 at 3x: free 36% / -6%
    ctl._collateral_guard(clock())
    c = ctl.collateral
    assert c and c["from"] == "txflow" and c["to"] == "lighter" and c["usd"] == pytest.approx(275.0)
    assert "COLLATERAL: move ~$275 txflow -> lighter" in ctl.status_line()
    ctl.tx.funding_paid = ctl.hl.funding_paid = 0.0
    ctl._collateral_guard(clock())
    assert ctl.collateral is None
    kinds = [r["kind"] for r in records(tmp_path)]
    assert kinds.count("collateral_alert") == 1 and "collateral_ok" in kinds


# ---------------------------------------------------------------- activity floor

def activity_pair(tmp_path, clock, **act):
    cfg = make_cfg(tmp_path, profile="default", activity={"weekly_usd": 20000.0, "slice_usd": 200.0,
                                                           "min_gap_h": 3.0, **act})
    clock.t = epoch_start(clock.t) + 3.5 * 86400                    # mid-epoch: $10k of volume is due
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0008)
    ctl.fb.ema["SOL"], ctl.fb.sign_since["SOL"] = 0.004, (1, clock.t - 10 * H)
    ctl.plans["BTC"] = MarketPlan(1, 800.0, 0.01, clock.t - 10 * H)
    return ctl


def test_activity_floor_rotates_toward_carry_weights_then_grows_and_never_cycles(tmp_path, clock):
    ctl = activity_pair(tmp_path, clock)
    ctl._activity(clock())
    assert ctl.plans["BTC"].usd == pytest.approx(600.0) and ctl.plans["SOL"].usd == pytest.approx(200.0)
    assert ctl.plans["SOL"].dir == 1 and ctl.why["SOL"].startswith("activity-floor rotate")
    assert ctl.ledger.activity_trades == 1
    ctl._activity(clock())                                           # min_gap_h: nothing more yet
    assert ctl.ledger.activity_trades == 1
    clock.advance(3.1 * H)
    ctl._activity(clock())                                           # BTC no longer over by a slice: grow SOL
    assert ctl.plans["SOL"].usd == pytest.approx(400.0) and ctl.plans["BTC"].usd == pytest.approx(600.0)
    assert [r["kind"] for r in records(tmp_path, "activity")] == ["activity", "activity"]
    assert ctl._act_last["SOL"][0] == "in"                           # SOL cannot be a donor for a day


def test_activity_floor_is_off_by_default_and_says_when_nothing_pays(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, make_cfg(tmp_path, profile="default"), carry=0.0001)
    ctl._activity(clock())
    assert ctl.ledger.activity_trades == 0 and not records(tmp_path, "activity_short")
    ctl = activity_pair(tmp_path / "b", clock)
    for s in ctl.markets:
        ctl.fb.ema[s] = 0.0001                                       # nothing pays a round trip
    ctl.plans["BTC"] = MarketPlan()
    ctl._activity(clock())
    assert ctl.ledger.activity_trades == 0
    assert [r["kind"] for r in records(tmp_path / "b", "activity_short")] == ["activity_short"]


# ---------------------------------------------------------------- Lighter: request budget, price grid, tape

class _A:
    def __init__(self, op):
        self.op = op


async def test_lighter_budget_defers_routine_sends_but_not_urgent_ones(tmp_path, clock):
    cfg = make_cfg(tmp_path, hedge_limits={"requests_per_min": 10, "reserve": 4, "count": "tx"})
    lim = SlidingWindow(10, clock=clock)
    ctl, *_ = build_pair(tmp_path, clock, cfg, limiter=lim)
    assert lim.try_acquire(6)
    maker = _A(Place("BTC", True, 80091.0, 0.001, 1, tif="post_only", tag="hedge"))
    ioc = _A(Place("BTC", True, 80050.0, 0.001, 2, tif="ioc", tag="hedge"))
    assert not await ctl._budget_ok(ctl.hl, [maker])                 # would eat into the reserve
    assert await ctl._budget_ok(ctl.hl, [ioc])                       # urgent: may use it
    assert lim.used() == 7 and "budget_wait" in [r["kind"] for r in records(tmp_path)]
    assert await ctl._budget_ok(ctl.tx, [maker])                     # TxFlow has no such budget here


def test_lighter_prices_sit_on_the_tick_grid(tmp_path, clock):
    sp = {"BTC": MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0)}
    leg = Leg(HEDGE, None, None, sp, None, venue="lighter")
    assert leg.px("BTC", 80000.04, up=True) == pytest.approx(80000.1)
    assert leg.px("BTC", 80000.06, up=False) == pytest.approx(80000.0)


def test_a_self_trade_on_the_hedge_tape_pauses(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock)
    ctl.hedge_account = "77"
    ctl.on_tape_hedge("BTC", [Trade("BTC", 1, 80000.0, 0.01, 0, True, 12, 13)])
    assert ctl.pair_risk.paused is None
    ctl.on_tape_hedge("BTC", [Trade("BTC", 2, 80000.0, 0.01, 0, True, 77, 77)])
    assert "self-trade" in ctl.pair_risk.paused


def test_paper_liquidation_uses_each_markets_maintenance(tmp_path, clock):
    from lbot.dn_app import DnPaperExchange
    from dn_fixtures import FakeFeed, HL_SPECS
    from lbot.orders import Fill
    feed = FakeFeed(HL_SPECS, clock)
    feed.set("BTC", 80000.0, 80000.0)
    feed.set("SOL", 100.0, 100.0)
    ex = DnPaperExchange(feed, HL_SPECS, 250.0, 0.3, 0.3, 0.0, clock=clock,
                         mmr_by_sym={"BTC": 0.012, "ETH": 0.012, "SOL": 0.024})
    ex.book.apply(Fill("BTC", True, 80000.0, 0.0125, clock(), 1))   # $1,000 short BTC
    ex.book.apply(Fill("SOL", True, 100.0, 10.0, clock(), 2))       # $1,000 short SOL
    assert ex.liq_distance_pct("BTC") == pytest.approx((250 - 12 - 24) / 1000 * 100)


# ---------------------------------------------------------------- config, keys

def test_leverage_is_checked_against_each_venue_and_risk_caps_are_derived(tmp_path):
    cfg = make_cfg(tmp_path, profile="default", leverage={"txflow": 20.0, "hedge": 25.0})
    dncfg.check_venue_leverage(cfg, "txflow", {"BTC": 75, "ETH": 75, "SOL": 50})
    with pytest.raises(EnvError, match="above the venue's max 20x for SOL"):
        dncfg.check_venue_leverage(cfg, "hedge", {"BTC": 50, "ETH": 50, "SOL": 20})
    rp = dncfg.leg_risk_params(cfg, "hedge")
    assert rp["leverage_cap"] == pytest.approx(25 * 1.25) and rp["max_gross_usd"] == pytest.approx(25 * 1.25 * 250)
    with pytest.raises(dncfg.core.ConfigError, match="entry floor"):          # 30x: 2.1% to liquidation at full size
        make_cfg(tmp_path, profile="default", leverage={"txflow": 20.0, "hedge": 30.0})
    assert dncfg.pair_notional(cfg) == pytest.approx(20 * 250 * 0.95)
    assert dncfg.exchange_leverage(cfg, "hedge", 25) == 25 and dncfg.exchange_leverage(cfg, "txflow", 75) == 25
    lc = dncfg.leg_cfg(cfg, "txflow", 75)
    assert lc["risk"]["leverage_cap"] == 25.0 and lc["dn"]["exchange_leverage"] == 25


def test_hyperliquid_is_refused_for_live_and_rh_pairs_with_txflow(tmp_path):
    cfg = make_cfg(tmp_path, hedge_env="hl")
    cfg.update({"live": True, "txflow": {"bot_permission_confirmed": True, "permission_reference": "x"}})
    with pytest.raises(EnvError, match="paper/testnet fallback"):
        dncfg.check_pair_gate(cfg, "live", True)
    cfg["dn"]["hedge_env"] = "rh"
    dncfg.check_pair_gate(cfg, "live", True)                         # every key present: Lighter-RH passes


def test_a_wallet_key_next_to_the_bot_is_refused(tmp_path):
    from lbot.dn_app import check_no_wallet_key
    (tmp_path / ".env").write_text("LIGHTER_ENV=rh\nLIGHTER_API_PRIVATE_KEY=ab\nTXFLOW_AGENT_PRIVATE_KEY=cd\n"
                                   "TXFLOW_ACCOUNT_ADDRESS=0x1\nLIGHTER_ACCOUNT_INDEX=5\n", encoding="utf-8")
    check_no_wallet_key(tmp_path)
    for bad in ("ETH_PRIVATE_KEY=ab", "L1_PRIVATE_KEY=ab", "MNEMONIC=a b c", "PRIVATE_KEY=ab", "WALLET_PK=ab"):
        (tmp_path / ".env").write_text(f"LIGHTER_ENV=rh\n{bad}\n", encoding="utf-8")
        with pytest.raises(EnvError, match="trading keys only"):
            check_no_wallet_key(tmp_path)


def test_no_code_anywhere_can_move_funds():
    """The bot never holds a withdrawal-capable key AND never signs a withdrawal or transfer: no such call or
    action type exists in lbot/ (Lighter SDK, TxFlow and Hyperliquid action names)."""
    calls = re.compile(r"\b(sign_withdraw|create_withdraw|withdraw|sign_transfer|transfer|transfer_same_master_account"
                       r"|usd_transfer|spot_transfer|withdraw_from_bridge|vault_usd_transfer|mint_shares|"
                       r"stake_assets)\s*\(")
    actions = re.compile(r"[\"'](withdraw3|vaultTransfer|tokenSend|usdSend|spotSend|usdClassTransfer|"
                         r"agentSendAsset|sendAsset|withdraw)[\"']")
    for p in (ROOT / "lbot").rglob("*.py"):
        src = p.read_text(encoding="utf-8")
        for i, line in enumerate(src.splitlines(), 1):
            assert not calls.search(line) and not actions.search(line), f"{p.name}:{i}: {line.strip()}"


# ---------------------------------------------------------------- audit-4 regressions

async def test_a4_h1_a_ghost_maker_hedge_blocks_neither_hedging_nor_the_guard(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, make_cfg(tmp_path, profile="default"), carry=0.004)
    await step(ctl, clock, txf, hlf)
    clock.advance(0.4)
    tx_ex.advance(clock.t)
    sell_through(txf, "BTC", 79999.0)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    mk = ctl.maker_hedge("BTC")
    assert mk is not None and mk.tif == "post_only"
    mk.status, mk.cancel_at = "cancelling", None                     # the cancel's answer never comes back
    await step(ctl, clock, txf, hlf, s=1.0, n=5)
    assert "ghost_hedge" in [r["kind"] for r in records(tmp_path)]
    new = ctl.maker_hedge("BTC")
    assert new is not None and new.cid != mk.cid                     # hedging went on


async def test_a4_m1a_an_unknown_outcome_maker_hedge_is_still_tracked(tmp_path, clock):
    from lbot.exchange import OpResult
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, make_cfg(tmp_path, profile="default"), carry=0.004)
    orig = hl_ex.submit

    async def unknown(ops):
        rep = await orig(ops)
        rep.results = [OpResult(False, "timeout") for _ in ops]
        return rep
    hl_ex.submit = unknown
    await step(ctl, clock, txf, hlf)
    clock.advance(0.4)
    tx_ex.advance(clock.t)
    sell_through(txf, "BTC", 79999.0)
    await step(ctl, clock, txf, hlf, s=0.5, n=2)
    cid = ctl.mhedge["BTC"]
    assert cid is not None and hl_ex.order(cid) is not None


def test_a4_m2_closing_hedges_take_never_rest(tmp_path, clock):
    ctl, *_ = build_pair(tmp_path, clock, make_cfg(tmp_path, profile="default"))
    ctl._closing = True
    assert ctl._should_take("BTC", 0.01, clock()) == "closing"


async def test_a4_l4_a_stop_pause_survives_a_restart(tmp_path, clock):
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock)
    (tmp_path / "STOP").write_text("")
    await ctl.safety_tick()
    (tmp_path / "STOP").unlink()
    ctl2, *_ = build_pair(tmp_path, clock)                           # restarted from the saved state
    assert ctl2.pair_risk.paused and "STOP" in ctl2.pair_risk.paused


def test_a4_m3_a_market_just_left_is_not_reentered(tmp_path, clock):
    cfg = make_cfg(tmp_path, profile="default")
    pl = Planner(cfg)
    fb = FundingBook(cfg["dn"]["carry"]["tau_h"], clock)
    fb.update(TX, "SOL", -0.002)
    fb.update(HEDGE, "SOL", 0.002)
    assert pl.decide("SOL", MarketPlan(0, 0.0, 0.0, clock() - 1 * H), fb, clock())[1] == "reentry-cooldown"
    assert pl.decide("SOL", MarketPlan(0, 0.0, 0.0, clock() - 13 * H), fb, clock()) == (1, "enter")
    assert cfg["dn"]["carry"]["tau_h"] == 12.0 and cfg["dn"]["carry"]["reentry_cooldown_h"] == 12.0


async def test_a4_l1_a_market_without_funding_does_not_freeze_the_others(tmp_path, clock):
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock)
    ctl.fb.rate.pop((HEDGE, "ETH"))
    ctl.fb.ema.pop("ETH")
    await step(ctl, clock, txf, hlf)
    assert ctl.plans["BTC"].dir == 1 and ctl.plans["ETH"].dir == 0


async def test_a4_l3_a_vetoed_ioc_hedge_is_not_counted_against_the_taker_cap(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf)
    clock.advance(0.4)
    tx_ex.advance(clock.t)
    orig = ctl.send

    async def veto_hedges(leg, ops, why=None):
        if leg is ctl.hl:
            return [None] * len(ops)
        return await orig(leg, ops, why)
    ctl.send = veto_hedges
    ctl.d["hedge"]["mode"] = "maker_first"
    ctl.naked_since["BTC"] = clock.t - 60                           # long overdue: the hedge must take
    sell_through(txf, "BTC", 79999.0)
    await tick_all(ctl)
    assert ctl.taker_day[1] == 0.0


def test_a4_l5_a_scale_down_keeps_the_min_hold_clock(tmp_path, clock):
    cfg = make_cfg(tmp_path, profile="default")
    pl = Planner(cfg)
    fb = FundingBook(12.0, clock)
    for s in cfg["markets"]:
        fb.update(TX, s, -0.001)
        fb.update(HEDGE, s, 0.001)
    t0 = clock() - 2 * H
    plans = {s: MarketPlan() for s in cfg["markets"]}
    plans["BTC"] = MarketPlan(1, 1000.0, 0.0125, t0)
    new, reasons, _ = pl.plan(plans, fb, 980.0, clock(), clock(), {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0})
    assert new["BTC"].usd == 1000.0                                  # a 2% dip is inside the 5% band
    new, reasons, _ = pl.plan(plans, fb, 900.0, clock(), clock(), {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0})
    assert new["BTC"].usd == pytest.approx(900.0) and new["BTC"].changed_at == t0


def test_a4_l9_the_carry_ema_survives_a_restart(clock):
    fb = FundingBook(12.0, clock)
    fb.update(TX, "SOL", -0.002)
    fb.update(HEDGE, "SOL", 0.002)
    fb.sign_since["SOL"] = (1, clock() - 5 * H)
    saved = json.loads(json.dumps(fb.dump()))
    clock.advance(600)
    fb2 = FundingBook(12.0, clock)
    fb2.restore(saved)
    assert fb2.carry("SOL") == pytest.approx(0.004) and fb2.sign_since["SOL"] == (1, clock() - 600 - 5 * H)
    clock.advance(3 * H)
    fb3 = FundingBook(12.0, clock)
    fb3.restore(saved)
    assert fb3.carry("SOL") is None                                  # too old: start fresh


def test_pre_event_advice_trims_earlier_and_caps_new_risk(tmp_path, clock):
    from types import SimpleNamespace
    ctl, *_ = build_pair(tmp_path, clock)
    t0 = ctl.threshold_pct("BTC")
    assert "event-leverage" not in ctl.entry_blockers("BTC", 0.0125)            # $1,000 on $1,000 at 3x: fine
    adv = SimpleNamespace(event=SimpleNamespace(name="CPI"), starts_in_s=1800.0, leverage_scale=0.5, adl_scale=0.75)
    ctl.vg = SimpleNamespace(pair_advice=lambda now: adv)
    assert ctl.threshold_pct("BTC") == pytest.approx(t0 / 0.75)
    assert "event-leverage" in ctl.entry_blockers("BTC", 0.025)                  # $2,000 > 1.5x on $1,000
    assert "event-leverage" not in ctl.entry_blockers("BTC", 0.0125)
    assert "EVENT CPI in 30 min" in ctl.status_line()
    ctl.vg = SimpleNamespace(pair_advice=lambda now: (_ for _ in ()).throw(RuntimeError("calendar")))
    assert ctl.advice() is None and ctl.threshold_pct("BTC") == pytest.approx(t0)


def test_a_volguard_block_stops_new_risk_only(tmp_path, clock):
    from types import SimpleNamespace
    ctl, *_ = build_pair(tmp_path, clock)
    seen = []
    ctl.vg = SimpleNamespace(reasons=lambda s, now: ["event:CPI"] if s == "BTC" else [], pair_advice=lambda now: None,
                             observe=lambda s, p, t: seen.append(s))
    assert "volguard" in ctl.entry_blockers("BTC", 0.001) and "volguard" not in ctl.entry_blockers("ETH", 0.01)
    assert "volguard" not in ctl.exit_blockers("BTC")
    ctl._observe(clock())
    assert set(seen) == {"BTC", "ETH", "SOL"}
