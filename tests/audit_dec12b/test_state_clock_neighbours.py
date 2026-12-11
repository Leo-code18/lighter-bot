"""12 Dec audit 2, lane "state and clock" (exits-4, clock-1, clock-2, clock-3, clock-5): the cases next to each fix
that must keep working, and old state files that must still load."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_gap, ...)

from dn_fixtures import Clock, build_pair, step, tick_all          # noqa: E402
from test_dn_gap import HOUR0, H, feed, gap_cfg, hold, records     # noqa: E402
from test_dn_pair_step import one_market                            # noqa: E402
from test_exits_restart import held                                 # noqa: E402
from lbot.strategies.delta_neutral import epoch_start              # noqa: E402

E = int(epoch_start(HOUR0) + 7 * 86400)    # a Monday 00:00 UTC
OLD = E - 7 * 86400


def _state(ctl):
    return json.loads(ctl.state_path.read_text(encoding="utf-8"))


def _rewrite(ctl, **change):
    d = _state(ctl)
    for k, v in change.items():
        if v is None:
            d.pop(k)
        else:
            d[k] = v
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")


# ------------------------------------------------------------------ exits-4
def _outage(tmp_path):
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, 0.01, -0.01)
    ctl.tx.down_since = clock() - cfg["dn"]["outage"]["flatten_after_min"] * 60.0 - 1.0
    ctl._outage_guard(clock())
    assert ctl.urgent_flatten and ctl.pair_risk.paused
    ctl.save_state()
    return clock, cfg, ctl


def test_exits4_an_old_state_file_without_the_flag_loads_as_before(tmp_path):
    clock, cfg, ctl = _outage(tmp_path)
    _rewrite(ctl, urgent_flatten=None)                      # written by the code before the fix
    back, *_ = build_pair(tmp_path, Clock(clock() + 60.0), cfg)
    assert not back.load_error and back.pair_risk.paused
    assert back.urgent_flatten is False and back.flattening is False


def test_exits4_the_flag_is_saved_and_restored_with_its_pause(tmp_path):
    clock, cfg, ctl = _outage(tmp_path)
    assert _state(ctl)["urgent_flatten"] is True
    back, *_ = build_pair(tmp_path, Clock(clock() + 60.0), cfg)
    assert back.urgent_flatten and back.flattening and back.pair_risk.paused


def test_exits4_resume_clears_it_for_good(tmp_path):
    """The venue is back and the operator resumed: a restart after that must not flatten again."""
    clock, cfg, ctl = _outage(tmp_path)
    ctl.resume()
    assert _state(ctl)["urgent_flatten"] is False and _state(ctl)["paused"] is None
    back, *_ = build_pair(tmp_path, Clock(clock() + 60.0), cfg)
    assert not back.urgent_flatten and not back.flattening and back.pair_risk.paused is None


def test_exits4_a_flag_without_its_pause_is_not_restored(tmp_path):
    clock, cfg, ctl = _outage(tmp_path)
    _rewrite(ctl, paused=None)                              # cannot be written by the bot; never act on it alone
    back, *_ = build_pair(tmp_path, Clock(clock() + 60.0), cfg)
    assert not back.urgent_flatten and not back.flattening


async def test_exits4_a_plain_kill_pause_stays_non_flattening_after_a_restart(tmp_path):
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    ctl.pair_risk.paused, ctl.pair_risk.flatten = "killed from console", False
    ctl.save_state()
    clock2 = Clock(clock() + 60.0)
    back, txf2, hlf2, tx2, hl2 = build_pair(tmp_path, clock2, cfg)
    back._plan = lambda now: None
    held(tx2, hl2, clock2, 0.01, -0.01)
    assert back.pair_risk.paused and not back.urgent_flatten and not back.flattening
    await step(back, clock2, txf2, hlf2, n=5)
    assert tx2.pos_units("BTC") == pytest.approx(0.01) and hl2.pos_units("BTC") == pytest.approx(-0.01)


def test_exits4_a_console_flatten_pause_is_flattening_from_the_first_tick(tmp_path):
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    ctl.pair_risk.paused, ctl.pair_risk.flatten = "flatten from console", True
    ctl.save_state()
    back, *_ = build_pair(tmp_path, Clock(clock() + 60.0), cfg)
    assert back.pair_risk.flatten and back.flattening and not back.urgent_flatten


# ------------------------------------------------------------------ clock-3
async def test_clock3_a_normal_monday_archives_the_old_week_once(tmp_path):
    clock = Clock(float(E - 30))
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    await tick_all(ctl)
    ctl.ledger.tx_volume = 500.0
    for t in (E + 0.5, E + 1.0, E + 3600.0):
        clock.t = t
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
    assert [L["epoch"] for L in ctl.ledgers] == [OLD] and ctl.ledger.epoch == E
    old = [r for r in records(ctl, "epoch") if r["epoch"] == OLD and not r.get("corrected")]
    assert len(old) == 1 and old[0]["tx_volume"] == 500.0
    # 12 Dec audit 2 review: the hour paid at Monday 00:00 is the old week's, booked after the roll: one corrected
    # record of the old week (readers take the last record of a week), never a second archive
    fixed = [r for r in records(ctl, "epoch") if r["epoch"] == OLD and r.get("corrected")]
    assert len(fixed) <= 1 and all(r["tx_volume"] == 500.0 for r in fixed)


async def test_clock3_a_step_back_keeps_booking_into_the_newer_week(tmp_path):
    clock = Clock(float(E - 30))
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    await tick_all(ctl)
    clock.t = E + 0.5
    await tick_all(ctl)
    assert ctl.ledger.epoch == E
    clock.t = E - 0.6
    ctl._roll_epoch(clock())
    assert ctl.ledger.epoch == E and [L["epoch"] for L in ctl.ledgers] == [OLD]


# ------------------------------------------------------------------ clock-1
async def _held_from(tmp_path, start):
    clock = Clock(float(start))
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    return clock, ctl, txf, hlf


async def test_clock1_the_hour_paid_at_monday_0000_goes_into_the_old_week(tmp_path):
    """No sleep: the hour held Sunday 23:00-24:00 is paid at Monday 00:00. 12 Dec audit 2 review: it is booked into
    the old week (epoch_start(ts - 1), the skeptic's fix_notes), with one corrected `epoch` record; the new week's
    ledger and budget do not carry it."""
    clock, ctl, txf, hlf = await _held_from(tmp_path, E - 300)
    clock.t = E + 60.0
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    assert sorted(ctl._fund_pending) == [E]
    feed(ctl, "BTC", {E: (0.0010, 0.0004)}, px=79000.0)
    await tick_all(ctl)
    assert ctl.ledger.epoch == E and ctl.ledger.boosted_h == 0 and ctl.ledger.funding_tx == 0
    old = [L for L in ctl.ledgers if L["epoch"] == OLD]
    assert len(old) == 1 and old[0]["boosted_h"] == 1 and old[0]["funding_tx"] != 0
    fixed = [r for r in records(ctl, "epoch") if r.get("corrected")]
    assert len(fixed) == 1 and fixed[0]["epoch"] == OLD and fixed[0]["boosted_h"] == 1


async def test_clock1_the_hour_paid_at_monday_0100_is_the_new_weeks(tmp_path):
    clock, ctl, txf, hlf = await _held_from(tmp_path, E + 60)
    clock.t = E + H + 60.0
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    assert sorted(ctl._fund_pending) == [E + H]
    feed(ctl, "BTC", {E + H: (0.0010, 0.0004)}, px=79000.0)
    await tick_all(ctl)
    assert ctl.ledger.boosted_h == 1 and not [r for r in records(ctl, "epoch") if r.get("corrected")]


async def test_clock1_hours_of_the_current_week_are_booked_as_before(tmp_path):
    clock, ctl, txf, hlf = await _held_from(tmp_path, E + 60)
    clock.advance(2 * H)
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    hours = [E + 3600, E + 7200]
    assert sorted(ctl._fund_pending) == hours
    feed(ctl, "BTC", {h: (0.0010, 0.0004) for h in hours}, px=79000.0)
    await tick_all(ctl)
    assert ctl.ledger.boosted_h == 2 and ctl.ledgers == [] and not records(ctl, "epoch")


async def test_clock1_late_hours_are_booked_once_and_journalled_as_a_corrected_epoch_record(tmp_path):
    clock, ctl, txf, hlf = await _held_from(tmp_path, E - 3 * H + 60)
    clock.advance(4 * H + 540.0)
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    hours = [E + k * 3600 for k in (-2, -1, 0, 1)]
    feed(ctl, "BTC", {h: (0.0010, 0.0004) for h in hours}, px=79000.0)
    await tick_all(ctl)
    await tick_all(ctl)                                     # nothing booked a second time
    assert ctl.ledger.boosted_h == 1                        # Monday 01:00 (00:00 was held Sunday: review)
    old = [L for L in ctl.ledgers if L["epoch"] == OLD]
    assert len(old) == 1 and old[0]["boosted_h"] == 3       # the archived dict replaced, not appended
    fixed = [r for r in records(ctl, "epoch") if r.get("corrected")]
    assert len(fixed) == 1 and fixed[0]["epoch"] == OLD and fixed[0]["boosted_h"] == 3
    assert fixed[0]["funding_tx"] == old[0]["funding_tx"] != 0
    assert len(records(ctl, "funding")) == 8 and len(records(ctl, "gap")) == 4


# ------------------------------------------------------------------ clock-2
def _paper_resume_cfg(tmp_path):
    cfg = gap_cfg(tmp_path, window_h=0)
    cfg["paper"]["resume"] = True
    return cfg


async def test_clock2_a_restart_in_the_same_week_restores_the_ledger_as_before(tmp_path):
    clock = Clock(float(E + 600))
    cfg = _paper_resume_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    await tick_all(ctl)
    ctl.ledger.tx_volume += 77.0
    ctl.save_state()
    clock.advance(600.0)
    back, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert back.ledger.epoch == E and back.ledger.tx_volume == 77.0
    assert back.ledgers == [] and not [r for r in records(back, "epoch")]


async def test_clock2_an_unreadable_old_week_ledger_is_dropped_without_pausing_the_bot(tmp_path):
    clock = Clock(float(E - 600))
    cfg = _paper_resume_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    await tick_all(ctl)
    ctl.save_state()
    d = _state(ctl)
    d["ledger"]["days_traded"] = 5                          # not a list
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    clock.advance(1200.0)
    back, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert back.resumed and not back.load_error and back.pair_risk.paused is None
    assert back.ledger.epoch == E and back.ledgers == []


async def test_clock2_the_old_weeks_restored_hours_are_booked_into_it(tmp_path):
    """The hour paid at Sunday 23:00 is noted, the bot is stopped before its settled record arrives and started
    again at Monday 00:10 (paper.resume keeps the noted hour): booked after the restart, it goes into the old
    week's ledger, archived at the start; so does the hour paid at Monday 00:00 (held Sunday 23:00-24:00: review)."""
    clock = Clock(float(E - H - 60))
    cfg = _paper_resume_cfg(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx_ex, hl_ex, "BTC", -0.015)
    await tick_all(ctl)
    clock.advance(90.0)                                     # Sunday 23:00:30: the hour 22:00-23:00 is noted
    txf.touch()
    hlf.touch()
    await tick_all(ctl)
    assert sorted(ctl._fund_pending) == [E - H]
    ctl.save_state()
    clock.advance(H + 540.0)                                # Monday 00:10
    back, txf2, hlf2, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert [L["epoch"] for L in back.ledgers] == [OLD]
    feed(back, "BTC", {E - H: (0.0010, 0.0004), E: (0.0010, 0.0004)}, px=79000.0)
    txf2.touch()
    hlf2.touch()
    await tick_all(back)
    await tick_all(back)
    old = [L for L in back.ledgers if L["epoch"] == OLD]
    assert old[-1]["boosted_h"] == 2 and back.ledger.boosted_h == 0


# ------------------------------------------------------------------ clock-5
MIDNIGHT = E


async def _loss_over_midnight(tmp_path, path):
    """path(t) -> equity; ticks every 5 s from 23:59:40 to 00:00:30. Returns (ctl, halted, start equities seen)."""
    clock = Clock(float(MIDNIGHT - 20))
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    ctl.d["loss_confirm_s"] = 20.0
    eq = [1000.0]
    ctl.trusted_equity = lambda: eq[0]
    await tick_all(ctl)
    halted, starts = False, []
    for t in range(MIDNIGHT - 15, MIDNIGHT + 31, 5):
        clock.t = float(t)
        eq[0] = path(t)
        txf.touch()
        hlf.touch()
        await tick_all(ctl)
        halted |= bool(ctl.pair_risk.loss_halt) or ctl.exit_all
        starts.append(ctl.pair_risk.start_equity)
    return ctl, halted, starts


def _limit(tmp_path):
    ctl, *_ = build_pair(tmp_path / "limit", Clock(float(MIDNIGHT)), gap_cfg(tmp_path / "limit", window_h=0), carry=0.0)
    return float(ctl.pair_risk.p["daily_loss_usd"])


async def test_clock5_a_loss_that_recovers_before_the_confirm_time_does_not_halt(tmp_path):
    """Seen at 23:59:45, back above the old day's limit at 00:00:05 (one tick before the 20 s): a glitch. The new
    day starts from the equity of its first tick, as before."""
    limit = _limit(tmp_path)
    ctl, halted, starts = await _loss_over_midnight(
        tmp_path, lambda t: 1000.0 - 1.5 * limit if t < MIDNIGHT + 5 else 1000.0 - 0.5 * limit)
    assert not halted and ctl._loss_carry is None
    assert ctl.pair_risk.start_equity == 1000.0 - 1.5 * limit


async def test_clock5_the_new_days_baseline_is_as_before(tmp_path):
    """No loss: the new day starts from the equity of its first tick, and nothing halts."""
    ctl, halted, starts = await _loss_over_midnight(tmp_path, lambda t: 1000.0 if t < MIDNIGHT else 1003.0)
    assert not halted and ctl.pair_risk.start_equity == 1003.0


async def test_clock5_after_a_carried_halt_the_new_day_baseline_is_as_before(tmp_path):
    limit = _limit(tmp_path)
    ctl, halted, starts = await _loss_over_midnight(tmp_path, lambda t: 1000.0 - 1.5 * limit)
    assert halted and ctl.exit_all and not ctl.pair_risk.loss_halt      # the old day's halt; the new day's is clear
    assert ctl.pair_risk.start_equity == 1000.0 - 1.5 * limit           # the equity of the new day's first tick
    assert _state(ctl)["exit_all"] is True


async def test_clock5_no_trusted_equity_over_midnight_drops_it_without_a_halt(tmp_path):
    clock = Clock(float(MIDNIGHT - 20))
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    ctl.d["loss_confirm_s"] = 20.0
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    eq = [1000.0]
    ctl.trusted_equity = lambda: eq[0]
    await tick_all(ctl)
    eq[0] = 1000.0 - 1.5 * limit
    for t in (MIDNIGHT - 15, MIDNIGHT - 10):
        clock.t = float(t)
        await tick_all(ctl)
    eq[0] = None
    for t in range(MIDNIGHT, MIDNIGHT + 41, 5):
        clock.t = float(t)
        await tick_all(ctl)
    assert not ctl.exit_all and not ctl.pair_risk.loss_halt and ctl._loss_carry is None


async def test_clock5_a_loss_halted_before_midnight_is_not_halted_twice_and_its_halt_clears(tmp_path):
    clock = Clock(float(MIDNIGHT - 120))
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, window_h=0), carry=0.0)
    ctl.d["loss_confirm_s"] = 20.0
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    eq = [1000.0]
    ctl.trusted_equity = lambda: eq[0]
    await tick_all(ctl)
    eq[0] = 1000.0 - 1.5 * limit
    for t in range(MIDNIGHT - 100, MIDNIGHT + 31, 5):
        clock.t = float(t)
        await tick_all(ctl)
        if t < MIDNIGHT - 70:
            continue
        if t < MIDNIGHT:
            assert ctl.pair_risk.loss_halt and ctl.exit_all
    assert ctl.pair_risk.loss_halt is None and ctl._loss_carry is None    # the halt clears at 00:00 UTC
    assert ctl.exit_all                                                    # flat until `resume`, as before
