"""Loop 1 (cost self-tuning): the allowlist, hard bounds, revert, the damped hill-climb, calibration, persistence."""
import copy
import json

import pytest

from lbot.strategies.dn_config import DN_DEFAULTS
from lbot.strategies.dn_tuning import KNOBS, Sample, Tuner
from dn_fixtures import Clock


def dn_dict():
    d = copy.deepcopy(DN_DEFAULTS["dn"])
    d["entry"].setdefault("offset_ticks", -1)
    d["legging"]["max_s"] = 10.0                     # the tests' config value (the shipped default is 30)
    d["hedge"]["slip_bps"] = 8.0                     # the tests' value (the shipped default is 5 on Lighter-RH)
    d["hedge"]["mode"] = "taker"                     # (maker_first would floor legging.max_s at maker_wait + 5)
    return d


def feed(tuner, clock, n, cost_bps, arm=None, delay=0.5, slip=1.0, wait=30.0, sym="BTC", notional=500.0):
    for _ in range(n):
        clock.advance(10)
        a = tuner._get("entry.offset_ticks") if arm is None else arm
        tuner.observe(Sample(clock.t, sym, notional, notional * cost_bps / 1e4, delay, slip, wait, a))


def run(tuner, clock, rounds=1):
    out = []
    for _ in range(rounds):
        clock.advance(tuner.eval_s)
        out += tuner.step()
    return out


def test_only_allowlisted_knobs_can_move_and_never_past_their_bounds():
    clock = Clock()
    d = dn_dict()
    t = Tuner(d, enabled=True, clock=clock)
    for forbidden in ("risk.max_gross_usd", "notional_usd", "legging.tolerance_usd", "alloc.min_weight",
                      "turnover", "carry.flip_horizon_h", "exchange_leverage"):
        with pytest.raises(KeyError):
            t.set(forbidden, 1.0, "test")
    assert t.set("hedge.slip_bps", 1000.0, "test") and d["hedge"]["slip_bps"] == KNOBS["hedge.slip_bps"].hi
    assert t.set("legging.max_s", -5.0, "test") and d["legging"]["max_s"] == KNOBS["legging.max_s"].lo
    t.set("entry.offset_ticks", 99, "test")
    assert d["entry"]["offset_ticks"] == 3 and isinstance(d["entry"]["offset_ticks"], int)
    paths = {k.path for k in KNOBS.values()}
    assert paths == {("entry", "offset_ticks"), ("hedge", "slip_bps"), ("legging", "max_s")}


def test_revert_restores_the_config_values_in_one_call(tmp_path):
    clock = Clock()
    d = dn_dict()
    j = []

    class J:
        def write(self, kind, **kw):
            j.append(kind)
    t = Tuner(d, enabled=True, clock=clock, journal=J())
    t.set("hedge.slip_bps", 5.0, "x")
    t.set("entry.offset_ticks", 2, "y")
    msg = t.revert()
    assert d["hedge"]["slip_bps"] == 8.0 and d["entry"]["offset_ticks"] == -1 and not t.overrides
    assert "hedge.slip_bps" in msg and j == ["tune", "tune", "tune_revert"]


def test_disabled_tuner_never_changes_anything():
    clock = Clock()
    d = dn_dict()
    t = Tuner(d, enabled=False, clock=clock)
    feed(t, clock, 200, 5.0, slip=0.1, delay=0.2)
    assert run(t, clock, 10) == [] and d == dn_dict()


def test_climb_moves_toward_cheaper_offsets_and_stops_at_the_bound():
    clock = Clock()
    d = dn_dict()
    t = Tuner(d, enabled=True, clock=clock)
    t.eval_s = 1
    cost = {-1: 6.0, 0: 5.0, 1: 4.0, 2: 3.0, 3: 2.0}           # further behind the touch is cheaper here
    for _ in range(60):
        feed(t, clock, t.climb["need"] + 1, cost[d["entry"]["offset_ticks"]])
        run(t, clock)
    assert t.climb["best"] == 3 and d["entry"]["offset_ticks"] in (2, 3)   # keeps re-testing its neighbour
    assert all(-1 <= h["to"] <= 3 for h in t.history if h["knob"] == "entry.offset_ticks")


def test_a_worse_trial_goes_back_and_the_next_step_needs_more_fills():
    clock = Clock()
    d = dn_dict()
    t = Tuner(d, enabled=True, clock=clock)
    t.eval_s = 1
    cost = {-1: 2.0, 0: 5.0, 1: 6.0, 2: 7.0, 3: 8.0}          # the config's arm is already the cheapest
    feed(t, clock, 30, cost[-1])
    assert "entry.offset_ticks" in run(t, clock) and d["entry"]["offset_ticks"] == 0      # explores
    feed(t, clock, 30, cost[0])
    run(t, clock)
    assert d["entry"]["offset_ticks"] == -1 and t.climb["need"] == 45 and t.climb["reversals"] == 1
    for _ in range(12):
        feed(t, clock, 130, cost[d["entry"]["offset_ticks"]])
        run(t, clock)
    assert t.climb["need"] == t.max_samples                  # damped: the samples per step only grow
    assert d["entry"]["offset_ticks"] in (-1, 0)


def test_a_trial_that_fills_too_slowly_is_rejected():
    clock = Clock()
    d = dn_dict()
    t = Tuner(d, enabled=True, clock=clock)
    t.eval_s = 1
    feed(t, clock, 30, 5.0)
    run(t, clock)
    assert d["entry"]["offset_ticks"] == 0
    feed(t, clock, 5, 1.0, wait=3600.0)                      # cheap but an hour per fill
    run(t, clock)
    assert d["entry"]["offset_ticks"] == -1


def test_calibration_moves_one_step_per_evaluation_toward_the_data():
    clock = Clock()
    d = dn_dict()
    t = Tuner(d, enabled=True, clock=clock)
    feed(t, clock, 40, 3.0, delay=0.6, slip=1.5)             # p95 slip 1.5 -> target 4; p95 delay 0.6 -> 2.4 -> 5
    changes = run(t, clock)
    assert "hedge.slip_bps" in changes and d["hedge"]["slip_bps"] == 7.0
    assert "legging.max_s" in changes and d["legging"]["max_s"] == 9.0
    run(t, clock, 10)
    assert d["hedge"]["slip_bps"] == 4.0 and d["legging"]["max_s"] == 5.0


def test_market_cost_rate_needs_data_and_is_capped():
    clock = Clock()
    t = Tuner(dn_dict(), enabled=True, clock=clock)
    feed(t, clock, 9, 7.5, sym="SOL")
    t.observe_held("SOL", 1000.0, 48.0)
    assert t.cost_rate("SOL") is None                         # 9 fills: not enough data yet
    feed(t, clock, 1, 7.5, sym="SOL")
    assert t.cost_rate("SOL") == pytest.approx(10 * 500 * 7.5e-4 / 48000 * 100)
    feed(t, clock, 50, 5000.0, sym="SOL")
    assert t.cost_rate("SOL") == 0.01


def test_state_survives_a_restart_and_foreign_keys_are_ignored(tmp_path):
    clock = Clock()
    p = tmp_path / "tuning.json"
    d = dn_dict()
    t = Tuner(d, enabled=True, clock=clock, state_path=p)
    t.set("hedge.slip_bps", 5.0, "x")
    raw = json.loads(p.read_text())
    raw["overrides"]["risk.max_gross_usd"] = 1e9              # a tampered or stale file
    raw["overrides"]["legging.max_s"] = 99
    p.write_text(json.dumps(raw))
    d2 = dn_dict()
    t2 = Tuner(d2, enabled=True, clock=clock, state_path=p)
    assert d2["hedge"]["slip_bps"] == 5.0
    assert d2["legging"]["max_s"] == 10.0                     # tighten-only: never above the config's 10 s
    assert "risk.max_gross_usd" not in t2.overrides


def test_overrides_are_ignored_when_tuning_is_off_or_the_config_changed(tmp_path):
    clock = Clock()
    p = tmp_path / "tuning.json"
    t = Tuner(dn_dict(), enabled=True, clock=clock, state_path=p)
    t.set("hedge.slip_bps", 5.0, "x")
    t.set("legging.max_s", 6.0, "x")
    off = dn_dict()
    Tuner(off, enabled=False, clock=clock, state_path=p)
    assert off["hedge"]["slip_bps"] == 8.0 and off["legging"]["max_s"] == 10.0      # the config rules
    changed = dn_dict()
    changed["hedge"]["slip_bps"] = 10.0                       # Jenson edited the config since
    Tuner(changed, enabled=True, clock=clock, state_path=p)
    assert changed["hedge"]["slip_bps"] == 10.0 and changed["legging"]["max_s"] == 6.0
    raw = json.loads(p.read_text())
    raw["overrides"]["legging.max_s"] = "not a number"
    p.write_text(json.dumps(raw))
    bad = dn_dict()
    Tuner(bad, enabled=True, clock=clock, state_path=p)       # does not crash
    assert bad["legging"]["max_s"] == 10.0


def test_legging_timeout_can_only_tighten():
    clock = Clock()
    d = dn_dict()
    t = Tuner(d, enabled=True, clock=clock)
    t.set("legging.max_s", 15.0, "try to loosen")
    assert d["legging"]["max_s"] == 10.0
    feed(t, clock, 40, 3.0, delay=4.0, slip=1.0)              # slow hedges: 4 x p95 = 16 s
    run(t, clock, 5)
    assert d["legging"]["max_s"] == 10.0


def test_cost_rate_covers_the_whole_window_at_the_real_tick_rate():
    clock = Clock()
    t = Tuner(dn_dict(), enabled=True, clock=clock)
    for _ in range(20):                                       # 20 fills of $500 at 1 bps = $1.00
        clock.advance(1)
        t.observe(Sample(clock.t, "SOL", 500.0, 500.0 * 1e-4, 0.5, 1.0, 30.0, -1))
    for _ in range(int(48 * 3600 / 0.5)):                     # $1,000 held for 48 h, observed every 0.5 s
        clock.advance(0.5)
        t.observe_held("SOL", 1000.0, 0.5 / 3600)
    assert t.cost_rate("SOL") == pytest.approx(1.0 / 48000 * 100, rel=0.02)   # was ~17x too high (audit-2 N7)


def test_cost_adjustments_only_shift_weight_between_markets():
    clock = Clock()
    t = Tuner(dn_dict(), enabled=True, clock=clock)
    for sym, bps in (("BTC", 2.0), ("ETH", 6.0)):
        for _ in range(12):
            clock.advance(1)
            t.observe(Sample(clock.t, sym, 500.0, 500.0 * bps / 1e4, 0.5, 1.0, 30.0, -1))
        t.observe_held(sym, 1000.0, 48.0)
    adj = t.cost_adjustments(["BTC", "ETH", "SOL"])
    assert adj["SOL"] == 0.0 and adj["BTC"] < 0 < adj["ETH"]
    assert adj["BTC"] + adj["ETH"] == pytest.approx(0.0)
