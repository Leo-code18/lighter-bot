"""13 Dec audit, the durability lane's fixes beyond the auditors' own tests: what each fix must still do, and what it
must leave as it was (disk-2/3 atomic_write, disk-4 the legging guard, crash-2/3/4, acct-1/3, jrnl-2). Paper exchanges
and the fixtures' fake clock; testnet/live legs are paper stand-ins. Nothing is started, nothing goes on the network."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, FakeFeed, HL_PX, HL_SPECS, TX_PX, TX_SPECS, build_pair, make_cfg, tick_all   # noqa: E402
from lbot.journal import Journal                                     # noqa: E402
from lbot.paper import Fill, PaperExchange                           # noqa: E402
from lbot.risk import DayStore, RiskManager, atomic_write            # noqa: E402
from lbot.strategies import dn_config as dncfg                       # noqa: E402
from lbot.strategies.delta_neutral import (FUNDING_BACK_H, HEDGE, TX, FundingBook, Leg, MarketPlan,   # noqa: E402
                                           PairController, epoch_start)
from lbot.strategies.dn_report import analyse                        # noqa: E402
from lbot.strategies.dn_risk import LegRisk                          # noqa: E402

H = 3600.0
HOUR0 = 1_800_000_000 // 3600 * 3600


def settled_cfg(tmp, resume=False):
    cfg = make_cfg(tmp, profile="mechanics", primary_env="rh", hedge_env="mainnet",
                   alloc={"mode": "equal", "max_weight": 1.0},
                   boost={"directions": {"BTC": -1}, "auto": {"window_h": 0, "lead": 3}}, funding={"settled": True})
    cfg["paper"]["resume"] = resume
    return cfg


def build(tmp, clock, cfg, mode):
    """build_pair with the controller in `mode` (the paper exchanges stand in for the venues' adapters)."""
    txf, hlf = FakeFeed(TX_SPECS, clock), FakeFeed(HL_SPECS, clock)
    for s in TX_SPECS:
        txf.set(s, *TX_PX[s])
        hlf.set(s, *HL_PX[s])
    cap, hl_cap = cfg["capital_usd"], cfg["dn"]["hedge_capital_usd"]
    tx_ex = PaperExchange(txf, TX_SPECS, cap, 0.3, 0.3, 1.5, clock=clock, latency_taker_s=0.4, taker_fee_bps=4.5,
                          modify_keeps_queue=True, mmr=0.012)
    hl_ex = PaperExchange(hlf, HL_SPECS, hl_cap, 0.3, 0.3, 1.5, clock=clock, latency_taker_s=0.3, taker_fee_bps=4.5,
                          mmr=0.0125)
    for f, ex in ((txf, tx_ex), (hlf, hl_ex)):
        f.on_trades.append(ex.on_trades)
        f.on_book.append(ex.on_book)
    root = Path(cfg["_root"])
    tx_risk = LegRisk(dncfg.leg_risk_params(cfg, TX), cap, TX_SPECS, root, leg=TX, dn=cfg["dn"], clock=clock)
    hl_risk = LegRisk(dncfg.leg_risk_params(cfg, HEDGE), hl_cap, HL_SPECS, root, leg=HEDGE, dn=cfg["dn"], clock=clock)
    pair = RiskManager(dncfg.leg_risk_params(cfg), cap + hl_cap, TX_SPECS, root,
                       day_store=DayStore(root / "state" / "day.json"), clock=clock)
    fb = FundingBook(cfg["dn"]["carry"]["tau_h"], clock, cfg["dn"]["carry"].get("exit_tau_h"))
    for s in TX_SPECS:
        fb.update(TX, s, 0.0)
        fb.update(HEDGE, s, 0.0)
    mmr = {s: 0.012 for s in TX_SPECS}
    ctl = PairController(cfg, mode, Leg(TX, tx_ex, txf, TX_SPECS, tx_risk, paper=True, mmr=mmr, venue="lighter"),
                         Leg(HEDGE, hl_ex, hlf, HL_SPECS, hl_risk, paper=True, mmr={**mmr}, venue="lighter"),
                         Journal(root / "logs" / "dn-test", prefix="dn"), pair, fb, clock=clock,
                         state_path=root / "state" / "dn.json")
    ctl.mono = clock
    return ctl, txf, hlf, tx_ex, hl_ex


def hold(tx_ex, hl_ex, units, hedge_units=None, sym="BTC", px=80000.0):
    hedge_units = -units if hedge_units is None else hedge_units
    for ex, u in ((tx_ex, units), (hl_ex, hedge_units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}} if u else {}})


def records(root, kind):
    out = []
    for f in sorted((Path(root) / "logs" / "dn-test").glob("dn-*.jsonl")):
        out += [r for r in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if r.get("kind") == kind]
    return out


async def advance(ctl, clock, txf, hlf, s):
    clock.advance(s)
    txf.touch()
    hlf.touch()
    await tick_all(ctl)


# ------------------------------------------------------------------------------------------------ disk-2 / disk-3

def test_atomic_write_gives_up_after_three_tries_and_the_day_store_still_pauses(tmp_path, monkeypatch):
    """A reader's momentary lock is retried (disk-3), but a lock that stays is still a failure: atomic_write raises,
    DayStore.save returns False and the pair pauses (a daily limit that cannot be remembered is not one)."""
    path = tmp_path / "x.json"
    atomic_write(path, "{}")
    tries = []

    def locked(src, dst, *a, **kw):
        tries.append(dst)
        raise PermissionError(13, "in use", str(dst))

    monkeypatch.setattr(os, "replace", locked)
    with pytest.raises(PermissionError):
        atomic_write(path, '{"a": 1}')
    assert len(tries) == 3 and json.loads(path.read_text(encoding="utf-8")) == {}      # the old file is intact
    clock = Clock()
    cfg = make_cfg(tmp_path)
    rm = RiskManager(dncfg.leg_risk_params(cfg), 2000.0, TX_SPECS, tmp_path,
                     day_store=DayStore(tmp_path / "state" / "day.json"), clock=clock)
    rm.tick_day(2000.0)
    assert rm.paused and "day state file" in rm.paused


def test_save_state_with_a_lock_that_stays_logs_and_carries_on(tmp_path, monkeypatch):
    clock = Clock()
    ctl, *_ = build_pair(tmp_path, clock, make_cfg(tmp_path))
    ctl.save_state()
    before = ctl.state_path.read_text(encoding="utf-8")
    monkeypatch.setattr(os, "replace", lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "in use")))
    ctl.plans["BTC"] = MarketPlan(1, 100.0, 0.001, clock())
    ctl.save_state()                                     # as before: logged, not raised
    assert ctl.state_path.read_text(encoding="utf-8") == before


# ------------------------------------------------------------------------------------------------ disk-4

async def test_legging_guard_counts_a_naked_start_after_a_backward_step_as_due(tmp_path):
    """The pair was naked when the wall clock stepped back an hour: naked_since is an hour in the future. How long it
    has been naked is unknown, so the guard's time is up (before, it waited the hour, ended only by an adverse move).
    The control: naked one second ago, the guard waits for legging.max_s as always."""
    out = {}
    for future in (False, True):
        clock = Clock()
        ctl, txf, hlf, tx, hl = build_pair(tmp_path / str(future), clock, make_cfg(tmp_path / str(future)))
        hold(tx, hl, 0.012, -0.006)                      # 0.006 BTC naked (~$480; tolerance $15)
        ctl.naked_since["BTC"] = clock() + (H if future else -1.0)
        ctl.naked_ref["BTC"] = ctl.tx.mid("BTC")
        await ctl._legging_guard("BTC", clock())
        out[future] = ctl.ledger.forced_flattens
    assert out == {False: 0, True: 1}


# ------------------------------------------------------------------------------------------------ crash-2

async def test_crash_2_paper_without_resume_and_an_old_noted_hour_restore_nothing(tmp_path):
    """Paper without paper.resume opens new accounts, which did not hold the noted hour: nothing is restored, as
    before. In testnet, a noted hour older than FUNDING_BACK_H is dropped (an old file books no ancient hours)."""
    nxt = HOUR0 + 3600
    for mode in ("paper", "testnet"):
        tmp = tmp_path / mode
        clock = Clock(float(HOUR0) + 60.0)
        cfg = settled_cfg(tmp)
        ctl, txf, hlf, tx_ex, hl_ex = build(tmp, clock, cfg, mode)
        hold(tx_ex, hl_ex, -0.015)
        await tick_all(ctl)
        await advance(ctl, clock, txf, hlf, H)
        assert nxt in ctl._fund_pending
        ctl.save_state()
        if mode == "testnet":
            clock.advance((FUNDING_BACK_H + 2) * H)      # the file lay unused for ten days
        again, *_ = build(tmp, clock, cfg, mode)
        assert again._fund_pending == {}, mode
        if mode == "testnet":
            assert again._funding_hour == nxt // 3600    # the hour count is restored: the next jump notes one hour


# ------------------------------------------------------------------------------------------------ crash-3

async def test_crash_3_testnet_save_holds_no_paper_section_and_clears_the_dirty_flag(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build(tmp_path, clock, cfg, "testnet")
    await tick_all(ctl)
    saves = []
    real = ctl.save_state
    ctl.save_state = lambda: (saves.append(clock()), real())[1]
    f = Fill("BTC", False, 80000.0, 0.005, clock(), 1, fee_usd=0.06, maker=True, mid=80000.05)
    tx_ex.book.apply(f)
    ctl.on_fill(ctl.tx, f)
    for _ in range(4):
        await advance(ctl, clock, txf, hlf, 15.0)        # the fill, then its hedge's fill: each saved once
    assert saves and saves[0] == clock() - 45.0
    saves.clear()
    for _ in range(4):
        await advance(ctl, clock, txf, hlf, 15.0)
    assert saves == []                                   # the flag was cleared: no save on every tick after it
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    assert "paper" not in d and "saved_at" not in d and d["ledger"]["tx_fills"] == 1


# ------------------------------------------------------------------------------------------------ crash-4

async def _monday(tmp, crash_edit=None):
    monday = epoch_start(1_800_000_000) + 7 * 86400
    clock = Clock(monday - 120.0)
    cfg = settled_cfg(tmp, resume=True)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, -0.015)
    await tick_all(ctl)
    await advance(ctl, clock, txf, hlf, 125.0)           # Monday 00:00:05: the week rolls, the hour is noted
    await advance(ctl, clock, txf, hlf, 3.0)
    return monday, clock, cfg, ctl, txf, hlf


async def test_crash_4_the_old_week_is_saved_only_while_an_hour_can_still_reach_it(tmp_path):
    monday, clock, cfg, ctl, txf, hlf = await _monday(tmp_path)
    old = monday - 7 * 86400
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    assert list(d["closed"]) == [str(old)]               # the noted Monday 00:00 hour still belongs to it
    ctl.note_settled(TX, "BTC", {monday: (0.0010, 0.8)})
    ctl.note_settled(HEDGE, "BTC", {monday: (0.0004, 0.32)})
    await advance(ctl, clock, txf, hlf, 1.0)
    assert monday not in ctl._fund_pending
    ctl.save_state()
    assert "closed" not in json.loads(ctl.state_path.read_text(encoding="utf-8"))   # booked: nothing to keep


async def test_crash_4_an_unreadable_old_week_costs_that_week_only(tmp_path):
    monday, clock, cfg, ctl, txf, hlf = await _monday(tmp_path)
    old = monday - 7 * 86400
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    d["closed"] = {str(old): {**d["closed"][str(old)], "tx_fees": "x"}, "not-a-week": {}}
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    again, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert not again.load_error and again.pair_risk.paused is None
    assert again._closed == {} and monday in again._fund_pending            # the run and its noted hour are kept
    del d["closed"]                                      # a file written before this change: loads as before
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    old_file, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert not old_file.load_error and old_file._closed == {} and monday in old_file._fund_pending


# ------------------------------------------------------------------------------------------------ acct-1 / acct-3

async def _legacy_pair(tmp_path, clock):
    cfg = make_cfg(tmp_path)
    cfg["paper"]["resume"] = True
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    assert not ctl.settle_on and not ctl.fund_settled
    ctl.pair_risk.paused = "test: hold still"
    hold(tx_ex, hl_ex, -0.015)
    await tick_all(ctl)
    return ctl, txf, hlf


async def test_acct_3_stale_rates_after_a_wake_keep_the_hours_owed_until_a_fresh_poll(tmp_path):
    """The first tick after a 4 h sleep runs before the funding poller: the rates are older than funding.stale_s.
    The five hours stay owed (nothing booked, no funding-skip) and are booked, each, at the first fresh poll, in one
    record per leg marked late and estimate."""
    ref_clock = Clock(float(HOUR0 + H - 30))
    ref, rtxf, rhlf = await _legacy_pair(tmp_path / "ref", ref_clock)
    await advance(ref, ref_clock, rtxf, rhlf, 60.0)
    one = ref.tx.funding_paid
    clock = Clock(float(HOUR0 + H - 30))
    ctl, txf, hlf = await _legacy_pair(tmp_path / "run", clock)
    await advance(ctl, clock, txf, hlf, 4 * H + 60.0)    # awake at 15:00:30, the rates polled before the sleep
    assert ctl.tx.funding_paid == 0.0 and ctl._fund_owed[(TX, "BTC")][0] == 5
    assert not records(tmp_path / "run", "funding-skip")
    ctl.fb.update(TX, "BTC", -0.001)                     # the poller has run
    ctl.fb.update(HEDGE, "BTC", 0.001)
    await advance(ctl, clock, txf, hlf, 1.0)
    assert ctl.tx.funding_paid == pytest.approx(5 * one, rel=0.01) and not ctl._fund_owed
    late = [r for r in records(tmp_path / "run", "funding") if r.get("late")]
    assert len(late) == 2 and all(r["hours"] == 5 and r["estimate"] for r in late)


async def test_acct_3_live_legs_still_book_one_hour_after_a_jump(tmp_path):
    """Testnet/live: the venue pays; the ledger keeps one hour's estimate after a jump, as before."""
    clock = Clock(float(HOUR0 + H - 30))
    ctl, txf, hlf = await _legacy_pair(tmp_path, clock)
    ctl.tx.paper = ctl.hl.paper = False                  # stand-ins for live adapters
    clock.advance(4 * H + 60.0)
    ctl.fb.update(TX, "BTC", -0.001)
    ctl.fb.update(HEDGE, "BTC", 0.001)
    ctl._book_funding(5)
    assert not ctl._fund_owed and ctl.tx.funding_paid == 0.0
    mid = ctl.tx.mid("BTC")
    assert ctl.ledger.funding_tx == pytest.approx(0.015 * mid * -0.001 / 100.0)      # short 0.015: one hour


# ------------------------------------------------------------------------------------------------ jrnl-2

T0 = 1797070324.0


def _f(dt, leg, side, sz, sym="BTC"):
    return {"t": T0 + dt, "kind": "fill", "leg": leg, "sym": sym, "side": side, "px": 80000.0, "sz": sz, "fee": 0.0,
            "maker": leg == "txflow", "cid": 1}


def _run(*recs):
    return [{"t": T0 - 100.0, "kind": "start", "resumed": False, "run_started": T0 - 100.0}, *recs]


def test_jrnl_2_an_exit_a_step_mismatch_and_a_legging_cut():
    a = analyse(_run(
        _f(0.0, "txflow", "sell", 0.1001), _f(0.5, "hedge", "buy", 0.1),          # an exit; the hedge's step is coarser
        {"t": T0 + 0.6, "kind": "hedged", "sym": "BTC", "after_s": 0.6},           # the rest is under the tolerance
        _f(10.0, "txflow", "buy", 0.2), _f(15.0, "txflow", "sell", 0.2),          # a legging cut on the primary
        {"t": T0 + 15.1, "kind": "hedged", "sym": "BTC", "after_s": 5.1},
        _f(100.0, "txflow", "buy", 0.05), _f(100.3, "hedge", "sell", 0.05)))
    # 0.5 s (the exit's lot, covered but for a step), 0.3 s; the cut lot waited for no hedge, the dust left by the
    # step mismatch is no phantom wait of the next fill
    assert a["hedge_delay_max_s"] == pytest.approx(0.5) and a["hedge_delay_med_s"] == pytest.approx(0.4)


def test_jrnl_2_an_old_record_without_its_side_still_reads():
    recs = _run(_f(0.0, "txflow", "buy", 0.1), _f(0.7, "hedge", "sell", 0.1))
    for r in recs[1:]:
        del r["side"]
    assert analyse(recs)["hedge_delay_max_s"] == pytest.approx(0.7)
