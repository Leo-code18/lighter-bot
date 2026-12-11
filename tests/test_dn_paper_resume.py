"""paper.resume and the sleep-aware heartbeat.

8 Dec 2026: a week-long paper run was reset twice in one day. The lid was closed, the laptop slept, and on waking
the main loop saw "safety loop silent 10640 s" and stopped the bot for a restart. A paper account lives in the
process, so each restart opened two new accounts at their opening balances, and the supervisor gave each restart
the full --hours again. A Windows restart the next day ended the run for good.

Now: (1) in paper a process that stood still is not a stuck safety loop; (2) with paper.resume the simulated
accounts, the plan and the run's end time are saved, and a restart goes on from them; (3) the supervisors give a
restart the hours that are LEFT."""
import json

import pytest

import run_bot
from lbot.dn_app import DnApp, paper_resume_check
from lbot.paper import parse_account
from lbot.strategies import dn_config as dncfg
from lbot.strategies.delta_neutral import HEDGE, TX
from dn_fixtures import Clock, build_pair, make_cfg, step
from test_dn_pair import open_btc


@pytest.fixture
def clock():
    return Clock()


def resume_cfg(tmp_path, on=True):
    cfg = make_cfg(tmp_path)
    cfg["paper"] = {**cfg["paper"], "resume": on}
    dncfg.validate_dn(cfg)
    return cfg


async def hedged_btc(ctl, clock, txf, hlf):
    """A BTC entry fill on the primary leg and its hedge: both paper accounts now hold a position."""
    await open_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.1)
    await step(ctl, clock, txf, hlf, s=0.4)
    assert ctl.tx.exchange.pos_units("BTC") > 0
    assert abs(ctl.tx.exchange.pos_units("BTC") + ctl.hl.exchange.pos_units("BTC")) < 1e-9


def journal(ctl) -> list[dict]:
    out = []
    for p in sorted(ctl.journal.folder.glob("dn-*.jsonl")):
        out += [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return out


# ---------------------------------------------------------------- the simulated account as data

async def test_a_paper_account_comes_back_from_its_snapshot(tmp_path, clock):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path / "a", clock, make_cfg(tmp_path / "a"))
    await hedged_btc(ctl, clock, txf, hlf)
    snap = json.loads(json.dumps(tx_ex.snapshot()))                  # as the state file holds it
    _, _, _, tx2, _ = build_pair(tmp_path / "b", clock, make_cfg(tmp_path / "b"))
    tx2.restore(snap)
    assert tx2.capital == tx_ex.capital and tx2.book.pos["BTC"] == tx_ex.book.pos["BTC"]
    assert tx2.equity() == pytest.approx(tx_ex.equity())
    assert not tx2.live_orders()                                     # nothing rests after a restart


@pytest.mark.parametrize("bad", [{}, {"capital": 250.0}, {"capital": "x", "pos": {}}, {"capital": float("nan"), "pos": {}},
                                 {"capital": 250.0, "pos": {"BTC": {"size": float("inf")}}},
                                 {"capital": 250.0, "pos": {"BTC": {"sise": 1.0}}}, {"capital": 250.0, "pos": [1, 2]}])
async def test_a_snapshot_that_is_not_one_changes_nothing(tmp_path, clock, bad):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await hedged_btc(ctl, clock, txf, hlf)
    cap, units = tx_ex.capital, tx_ex.pos_units("BTC")
    with pytest.raises((KeyError, TypeError, ValueError)):
        tx_ex.restore(bad)
    with pytest.raises((KeyError, TypeError, ValueError)):
        parse_account(bad)
    assert tx_ex.capital == cap and tx_ex.pos_units("BTC") == units


# ---------------------------------------------------------------- the controller saves and restores the run

async def test_a_restart_goes_on_from_the_saved_accounts_and_plan(tmp_path, clock):
    cfg = resume_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    assert ctl.paper_resume
    await hedged_btc(ctl, clock, txf, hlf)
    ctl.hl.funding_paid, ctl.tx.funding_paid = 0.37, -0.12
    ctl._paper_transit = [(clock.t + 600.0, HEDGE, 40.0)]
    ctl.run_info = {"started": clock.t - 3600.0, "deadline": clock.t + 7200.0, "hours": 3.0}
    ctl.save_state()
    eq = {l.name: l.equity() for l in (ctl.tx, ctl.hl)}
    units = {l.name: l.exchange.pos_units("BTC") for l in (ctl.tx, ctl.hl)}
    plan = ctl.plans["BTC"]

    clock.advance(900.0)                                             # down for a quarter of an hour
    ctl2, txf2, hlf2, tx2, hl2 = build_pair(tmp_path, clock, cfg)    # a new process: new accounts, same state file
    assert ctl2.resumed is not None and not ctl2.load_error
    assert {l.name: l.exchange.pos_units("BTC") for l in (ctl2.tx, ctl2.hl)} == units
    assert ctl2.tx.equity() == pytest.approx(eq[TX]) and ctl2.hl.equity() == pytest.approx(eq[HEDGE])
    assert (ctl2.tx.funding_paid, ctl2.hl.funding_paid) == (-0.12, 0.37)
    assert ctl2._paper_transit == [(clock.t - 900.0 + 600.0, HEDGE, 40.0)]
    assert ctl2.run_info == {"started": clock.t - 900.0 - 3600.0, "deadline": clock.t - 900.0 + 7200.0, "hours": 3.0}
    assert ctl2.plans["BTC"] == plan
    assert ctl2.resumed["units"][TX]["BTC"] == units[TX] and ctl2.resumed["saved_at"] == clock.t - 900.0
    ctl2.sync_plans_to_positions()
    assert ctl2.plans["BTC"] == plan                                 # the held direction is the plan's: unchanged
    await step(ctl2, clock, txf2, hlf2, n=4)                         # and the bot trades on from there
    assert tx2.pos_units("BTC") + hl2.pos_units("BTC") == pytest.approx(0.0, abs=1e-9)


async def test_without_paper_resume_a_restart_opens_new_accounts(tmp_path, clock):
    cfg = resume_cfg(tmp_path, on=False)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    assert not ctl.paper_resume
    await hedged_btc(ctl, clock, txf, hlf)
    ctl.save_state()
    saved = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    assert "paper" not in saved and "run" not in saved               # the state file is what it always was
    ctl2, _, _, tx2, hl2 = build_pair(tmp_path, clock, cfg)
    assert ctl2.resumed is None and tx2.pos_units("BTC") == 0 and tx2.capital == cfg["capital_usd"]


async def test_a_state_file_from_before_paper_resume_starts_flat(tmp_path, clock):
    """paper.resume switched on over a state file that has no accounts in it: nothing to restore, no error."""
    off = resume_cfg(tmp_path, on=False)
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock, off)
    await hedged_btc(ctl, clock, txf, hlf)
    ctl.save_state()
    ctl2, _, _, tx2, _ = build_pair(tmp_path, clock, resume_cfg(tmp_path))
    assert ctl2.resumed is None and not ctl2.load_error and tx2.pos_units("BTC") == 0


async def test_half_a_saved_account_restores_neither_leg(tmp_path, clock):
    cfg = resume_cfg(tmp_path)
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock, cfg)
    await hedged_btc(ctl, clock, txf, hlf)
    ctl.save_state()
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    d["paper"]["legs"][HEDGE]["account"]["pos"]["BTC"]["size"] = "not a number"
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    ctl2, _, _, tx2, hl2 = build_pair(tmp_path, clock, cfg)
    assert ctl2.load_error and ctl2.resumed is None
    assert tx2.pos_units("BTC") == 0 and hl2.pos_units("BTC") == 0   # not one leg long and the other flat
    assert tx2.capital == cfg["capital_usd"] and hl2.capital == cfg["dn"]["hedge_capital_usd"]


async def test_a_fill_is_on_disk_within_seconds(tmp_path, clock):
    cfg = resume_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    await step(ctl, clock, txf, hlf)
    ctl.save_state()
    await hedged_btc(ctl, clock, txf, hlf)
    assert ctl._paper_dirty
    await step(ctl, clock, txf, hlf, s=0.5, n=6)                     # 3 s later, no 5-minute ledger write needed
    saved = json.loads(ctl.state_path.read_text(encoding="utf-8"))["paper"]["legs"]
    assert saved[TX]["account"]["pos"]["BTC"]["size"] == pytest.approx(tx_ex.pos_units("BTC"))
    assert saved[HEDGE]["account"]["pos"]["BTC"]["size"] == pytest.approx(hl_ex.pos_units("BTC"))
    assert not ctl._paper_dirty


async def test_an_idle_paper_bot_saves_once_a_minute(tmp_path, clock):
    """So that a restart knows to the minute how long the bot was down, and the ledger's hours lose a minute at
    most. 11 Dec: a bot stopped for 33 s logged "CONTINUES after 269 s down": the age of a state file that an idle
    bot only wrote with the 5-minute ledger record."""
    cfg = resume_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    await hedged_btc(ctl, clock, txf, hlf)
    await step(ctl, clock, txf, hlf, s=0.5, n=8)                     # the fill is on disk; nothing changes from here
    saved_at = lambda: json.loads(ctl.state_path.read_text(encoding="utf-8"))["saved_at"]      # noqa: E731
    t0 = saved_at()
    await step(ctl, clock, txf, hlf, s=1.0, n=45)
    assert saved_at() == t0, "an account that does not change is not written on every tick"
    await step(ctl, clock, txf, hlf, s=1.0, n=20)
    assert t0 < saved_at() and clock.t - saved_at() <= 60.0
    clock.advance(33.0)                                              # killed, and started again 33 s later
    ctl2, *_ = build_pair(tmp_path, clock, cfg)
    assert 33.0 <= clock.t - ctl2.resumed["saved_at"] <= 33.0 + 60.0


# ---------------------------------------------------------------- continue or start fresh

async def test_resume_check_says_why_a_fresh_run_starts(tmp_path, clock):
    cfg = resume_cfg(tmp_path)
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock, cfg)
    path = ctl.state_path
    assert paper_resume_check(path, cfg, clock.t) == "no saved run"
    await hedged_btc(ctl, clock, txf, hlf)
    ctl.run_info = {"started": clock.t, "deadline": clock.t + 3600.0, "hours": 1.0}
    ctl.save_state()
    assert paper_resume_check(path, cfg, clock.t + 60.0) is None                       # it goes on
    assert "fresh" in paper_resume_check(path, cfg, clock.t + 60.0, fresh=True)
    assert "end time" in paper_resume_check(path, cfg, clock.t + 3600.0)
    other = resume_cfg(tmp_path)
    other["dn"]["hedge_capital_usd"] = cfg["dn"]["hedge_capital_usd"] + 500.0
    assert "changed" in paper_resume_check(path, other, clock.t + 60.0)
    path.write_text("{not json", encoding="utf-8")
    assert "could not be read" in paper_resume_check(path, cfg, clock.t + 60.0)


async def test_resume_check_reads_the_accounts_as_the_restore_does(tmp_path, clock):
    cfg = resume_cfg(tmp_path)
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock, cfg)
    await hedged_btc(ctl, clock, txf, hlf)
    ctl.save_state()
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    d["paper"]["legs"][TX]["account"]["pos"]["BTC"]["avg_px"] = None
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    assert "could not be read" in paper_resume_check(ctl.state_path, cfg, clock.t)


async def test_a_run_with_no_end_time_always_goes_on(tmp_path, clock):
    cfg = resume_cfg(tmp_path)
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock, cfg)
    ctl.run_info = {"started": clock.t, "deadline": None, "hours": None}
    ctl.save_state()
    assert paper_resume_check(ctl.state_path, cfg, clock.t + 30 * 86400.0) is None


def test_the_run_key_follows_what_makes_a_run_a_different_run(tmp_path):
    cfg = resume_cfg(tmp_path)
    key = dncfg.paper_run_key(cfg)
    lev = resume_cfg(tmp_path)
    lev["dn"]["leverage"] = {"txflow": 2.0, "hedge": 2.0}            # may change in the middle of a run
    assert dncfg.paper_run_key(lev) == key
    for change in ({"markets": ["ETH"]}, {"capital_usd": 123.0}):
        other = {**resume_cfg(tmp_path), **change}
        assert dncfg.paper_run_key(other) != key
    assert json.loads(json.dumps(key)) == key                        # it compares equal after the state file


def test_paper_resume_must_be_a_boolean(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg["paper"]["resume"] = "yes"
    with pytest.raises(Exception, match="paper.resume"):
        dncfg.validate_dn(cfg)
    assert dncfg.default_config()["paper"]["resume"] is False        # off unless a run asks for it


# ---------------------------------------------------------------- the run's end time belongs to the run

def app_for(ctl, hours):
    app = DnApp.__new__(DnApp)
    app.ctl, app.hours, app.fresh_why = ctl, hours, None
    return app


async def test_a_fresh_run_ends_hours_from_now_and_a_continued_one_keeps_its_end(tmp_path, clock):
    cfg = resume_cfg(tmp_path)
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock, cfg)
    now = clock.t
    rec = app_for(ctl, 168.0)._paper_run(now)
    assert rec["resumed"] is False and rec["run_deadline"] == now + 168 * 3600.0 and rec["run_started"] == now
    assert json.loads(ctl.state_path.read_text(encoding="utf-8"))["run"]["deadline"] == now + 168 * 3600.0

    clock.advance(40 * 3600.0)                                       # a crash 40 hours in; the supervisor restarts
    ctl2, _, _, _, _ = build_pair(tmp_path, clock, cfg)
    rec2 = app_for(ctl2, 128.0)._paper_run(clock.t)                  # whatever --hours this start was given
    assert rec2["resumed"] is True and rec2["run_deadline"] == now + 168 * 3600.0
    assert rec2["run_started"] == now and rec2["down_s"] == 40 * 3600


async def test_without_paper_resume_the_start_record_is_unchanged(tmp_path, clock):
    ctl, _, _, _, _ = build_pair(tmp_path, clock, resume_cfg(tmp_path, on=False))
    assert app_for(ctl, 6.0)._paper_run(clock.t) == {}


# ---------------------------------------------------------------- supervisors: a restart gets the hours left

def test_a_restart_gets_the_hours_that_are_left():
    t0 = 1_800_000_000.0
    deadline = t0 + 168 * 3600.0
    assert run_bot.hours_args(168.0, deadline, True, t0) == ["--hours", "168.0"]
    assert run_bot.hours_args(168.0, deadline, False, t0 + 15 * 3600.0) == ["--hours", "153.0000"]
    assert run_bot.hours_args(168.0, deadline, False, deadline + 1.0) is None       # nothing left to run
    assert run_bot.hours_args(None, None, True, t0) == [] and run_bot.hours_args(None, None, False, t0) == []


# ---------------------------------------------------------------- the heartbeat and a computer that slept

async def test_a_computer_that_slept_does_not_stop_a_paper_bot(tmp_path, clock):
    ctl, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf)
    assert tx_ex.live_orders()                                       # an entry order rests
    clock.advance(10_640.0)                                          # the lid was closed for three hours
    assert await ctl.tick() is False                                 # the main loop wakes first
    assert ctl.fatal is None and not ctl._stop_req
    assert any(r["kind"] == "frozen" and r["s"] == 10_640 for r in journal(ctl))
    assert all(o.status == "cancelling" for o in tx_ex.live_orders())   # priced before the sleep: taken off
    txf.touch()
    hlf.touch()
    await ctl.safety_tick()                                          # the safety loop is back a moment later
    clock.advance(0.5)
    assert await ctl.tick() is False and ctl.fatal is None


async def test_after_a_sleep_a_safety_loop_that_stays_silent_still_stops_the_bot(tmp_path, clock):
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf)
    clock.advance(3600.0)
    assert await ctl.tick() is False and ctl.fatal is None           # woke up: 10 s of grace
    clock.advance(5.0)
    assert await ctl.tick() is False and ctl.fatal is None
    clock.advance(6.0)                                               # 11 s after waking and still no safety tick
    assert await ctl.tick() is True and ctl.fatal and ctl._stop_req


async def test_a_stuck_safety_loop_is_not_mistaken_for_a_sleep(tmp_path, clock):
    """The main loop kept ticking while the safety loop was silent: that is the stall the rule was written for."""
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf)
    for _ in range(140):                                             # 70 s of main ticks, no safety tick
        clock.advance(0.5)
        if await ctl.tick():
            break
    assert ctl.fatal and "safety loop silent" in ctl.fatal


async def test_testnet_and_live_keep_the_restart_after_a_sleep(tmp_path, clock):
    ctl, txf, hlf, _, _ = build_pair(tmp_path, clock)
    await step(ctl, clock, txf, hlf)
    ctl.mode = "testnet"                                             # there a restart re-reads the venues
    clock.advance(3600.0)
    assert await ctl.tick() is True and ctl.fatal and ctl._stop_req
