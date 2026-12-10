"""tools/dn_gap_backtest.py: the direction rules it compares, pinned to the bot's own rule and planner."""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest

from lbot.strategies import dn_config as dncfg
from lbot.strategies import dn_gap
from lbot.strategies.delta_neutral import FundingBook, MarketPlan, Planner, one_way_cost_bps
from dn_fixtures import Clock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import dn_gap_backtest as gb  # noqa: E402

HOUR0 = 1_800_000_000 // 3600 * 3600


def series(seed: int, n: int = 600, storm: int = 0) -> list[float]:
    """Settled gaps with regimes, as the exchanges print them: many hours with none, the rest leaning one way for
    days. `storm`: small gaps one way and, one day in five, big ones (storm x 0.0001 %/h) the other way, so the
    count of hours and the carry disagree: that is what the entry bar and the level exit are for."""
    rng = random.Random(seed)
    out, lean = [], 1
    for i in range(n):
        if i % rng.choice([60, 90, 150]) == 0:
            lean = -lean
        r = rng.random()
        if storm:
            big = (i // 24) % 5 == 3 and r < 0.5
            out.append(round(-lean * storm * 1e-4, 6) if big else 0.0 if r < 0.30 else round(lean * 1e-4, 6))
        else:
            out.append(0.0 if r < 0.45 else round(lean * rng.choice([1, 2, 4, 9]) * 1e-4, 6) if r < 0.85
                       else round(-lean * rng.choice([1, 3, 12]) * 1e-4, 6))
    return out


def example_cfg() -> dict:
    return dncfg.load_dn_config(str(ROOT / "config.dn-lighter-hedge.example.yaml"))


def test_the_tool_plans_with_the_example_configs_numbers():
    cfg = example_cfg()
    d = cfg["dn"]
    assert gb.ONE_WAY_PCT == pytest.approx(one_way_cost_bps(cfg) / 100.0)
    assert gb.TAU_H == d["carry"]["tau_h"] and gb.CONFIRM_H == d["carry"]["flip_confirm_h"]
    assert gb.COOL_H == d["carry"]["reentry_cooldown_h"] and gb.EXIT_HORIZON_H == d["carry"]["exit_horizon_h"]
    assert gb.MIN_HOLD_H == dncfg.turnover(cfg)["min_hold_h"] and d["carry"].get("exit_tau_h") is None
    assert dncfg.boost_auto(cfg) == (48, 6)             # ... and its defaults are the config's rule


def test_each_rule_decides_an_hour_before_the_hour():
    gaps = [0.0004, 0.0004, -0.0002, 0.0, -0.0002, -0.0002]
    assert gb.rule_fixed(gaps, -1) == [-1] * 6
    assert gb.rule_last_sign(gaps, start=1) == [1, -1, -1, 1, 1, 1]        # the hour before's sign; no gap: it stays
    assert gb.rule_hindsight(gaps, start=1) == [-1, -1, 1, 1, 1, 1]        # the hour's own sign: not available
    g = series(3)
    for w, lead in ((24, 3), (48, 6)):
        assert gb.rule_majority(g, w, lead, start=1) == [1] + dn_gap.replay(g, 1, w, lead)[:-1]
    # the first hour is always held in the direction it started with
    assert gb.rule_majority([0.0004] * 30, 24, 3, start=1)[:5] == [1, 1, 1, 1, -1]


def test_a_turn_costs_the_full_figure_and_a_move_to_or_from_flat_half_of_it():
    gaps = [0.0004] * 168
    r = gb.evaluate(gaps, [-1] * 100 + [1] * 68, 168, turn_bps=7.0)
    assert r["turns"] == 1.0 and r["cost"] == pytest.approx(0.70)            # 7 bps of $1,000
    assert r["boosted"] == pytest.approx(100 / 168) and r["wrong"] == pytest.approx(68 / 168)
    assert r["carry"] == pytest.approx((100 - 68) * 0.0004 / 100 * 1000)     # the boosted direction earns the gap
    half = gb.evaluate(gaps, [-1] * 100 + [0] * 68, 168, turn_bps=7.0)
    assert half["cost"] == pytest.approx(0.35) and half["flat"] == pytest.approx(68 / 168)


def bot_planner(gaps: list[float], window: int, lead: int, min_carry: float, start: int) -> list[int]:
    """The bot's own Planner, run hour by hour on settled gaps: what it holds when each hour ends. The direction
    of an hour comes from the hours settled before it (PairController._gap_decide), the carry EMA from the same
    hours, and the level exit's clock is kept as PairController._plan keeps it."""
    cfg = example_cfg()
    cfg["dn"]["boost"]["auto"] = {"window_h": window, "lead": lead}
    cfg["dn"]["boost"]["min_carry_pct_h"] = min_carry
    pl = Planner(cfg)
    clock = Clock(float(HOUR0))
    fb = FundingBook(cfg["dn"]["carry"]["tau_h"], clock)
    plans = {"BTC": MarketPlan()}
    below: dict[str, float | None] = {"BTC": None}
    want_after = dn_gap.replay(gaps, start, window, lead)
    out = []
    for t, g in enumerate(gaps):
        pl.boost["BTC"] = start if t == 0 else want_after[t - 1]
        for _ in range(3):                               # an exit and the way back in are two plans
            p, c = plans["BTC"], fb.carry_exit("BTC")
            if p.dir and c is not None and c * p.dir < pl.boost_exit_level():
                below["BTC"] = below["BTC"] or clock()
            else:
                below["BTC"] = None
            new, _, _ = pl.plan(plans, fb, 712.5, clock(), clock(), {"BTC": 80000.0}, below_since=below)
            same = new["BTC"].__dict__ == plans["BTC"].__dict__
            plans = new
            if same:
                break
        out.append(plans["BTC"].dir)
        clock.advance(3600.0)
        fb._step("BTC", -g, clock())                     # the hour settles: carry = hedge - primary = -gap
    return out


CASES = [(seed, storm, bar) for seed in (1, 2, 5) for storm in (0, 60, 150) for bar in (0.0, -0.0003, -0.003)]


@pytest.mark.parametrize("seed,storm,min_carry", CASES)
def test_the_planner_model_is_the_bots_planner(seed, storm, min_carry):
    gaps = series(seed, storm=storm)
    for window, lead in ((24, 3), (48, 6)):
        want = bot_planner(gaps, window, lead, min_carry, start=-1)
        got = gb.rule_planner(gaps, window, lead, min_carry, start=-1)
        assert got == want, next((i, got[i], want[i]) for i in range(len(gaps)) if got[i] != want[i])
        assert len({*want}) == 3                         # long, short and flat: the series does make it move


def test_the_planner_model_meets_every_branch():
    """A turn, a turn the entry bar kept out, the level exit and the min hold all happen in these series: a model
    that matched the planner where nothing happens would prove nothing."""
    seen = set()
    for seed, storm, bar in CASES:
        gaps = series(seed, storm=storm)
        for window, lead in ((24, 3), (48, 6)):
            d, rule = gb.rule_planner(gaps, window, lead, bar), gb.rule_majority(gaps, window, lead)
            for i in range(1, len(d)):
                if d[i] == 0 and d[i - 1] != 0:
                    seen.add("left at the level" if rule[i] == d[i - 1] else "turned, and the bar kept it out")
                if d[i] != 0 and d[i - 1] == -d[i]:
                    seen.add("turned round")
                if d[i] != 0 and d[i] != rule[i]:
                    seen.add("held past a turn: min hold")
    assert seen == {"left at the level", "turned, and the bar kept it out", "turned round", "held past a turn: min hold"}


def test_the_tool_reads_its_cache_and_prints_both_tables(tmp_path, monkeypatch, capsys):
    n = 24 * 40
    hours = [HOUR0 + i * 3600 for i in range(n)]
    g = series(21, n)
    data = {"at": HOUR0, "markets": {e: {"AAA": {"market_id": 1, "daily_quote_token_volume": 5e6,
                                                 "min_initial_margin_fraction": 500},
                                         "BBB": {"market_id": 2, "daily_quote_token_volume": 5e4,
                                                 "min_initial_margin_fraction": 2000}} for e in gb.ENVS},
            "fundings": {"rh": {"AAA": [[h, round(0.0012 + x, 6), 1.0] for h, x in zip(hours, g)],
                                "BBB": [[h, 0.0012, 1.0] for h in hours]},
                         "mainnet": {"AAA": [[h, 0.0012, 1.0] for h in hours[5:]],       # five hours fewer
                                     "BBB": [[h, 0.0012, 1.0] for h in hours]}}}
    cache = tmp_path / "f.json"
    cache.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(gb, "CACHE", cache)
    ts, gaps = gb.gaps_of(data, "AAA")
    assert ts == hours[5:] and gaps == pytest.approx(g[5:])                 # only hours both exchanges settled
    assert gb.max_leverage(data, "AAA") == 20 and gb.volume(data, "BBB") == 5e4
    assert gb.main(["--weeks", "4", "--weekly", "--planner"]) == 0
    out = capsys.readouterr().out
    assert "1 markets" in out and "AAA" in out and "BBB" not in out         # under --min-volume
    assert "hindsight (not possible)" in out and "majority 48 h +6" in out and "week by week" in out
    assert gb.main(["--markets", "bbb", "--weeks", "4", "--window", "36", "--lead", "5"]) == 0
    assert "majority 36 h +5" in capsys.readouterr().out
    monkeypatch.setattr(gb, "CACHE", tmp_path / "none.json")
    with pytest.raises(SystemExit, match="fetch"):
        gb.main([])
