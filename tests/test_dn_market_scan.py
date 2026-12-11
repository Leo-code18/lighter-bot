"""tools/dn_market_scan.py: which markets to run the Lighter Hedge boost pair on."""
from __future__ import annotations

import calendar
import json
import math
import random
import sys
from pathlib import Path

import pytest

from lbot.strategies import dn_gap

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import dn_gap_backtest as gb  # noqa: E402
import dn_market_scan as ms  # noqa: E402

FRI = calendar.timegm((2026, 12, 11, 0, 0, 0))          # Friday 11 Dec 2026 00:00 UTC: a points week starts
H = 3600


def test_a_points_week_runs_from_friday_to_friday_utc():
    assert calendar.weekday(2026, 12, 11) == 4
    w = ms.points_week(FRI + H)                          # the hour 00:00-01:00, settled at 01:00: the new week's first
    assert ms.points_week(FRI) == w - 1                  # the hour that ENDS at Friday 00:00 is Thursday's last
    assert ms.points_week(FRI + 168 * H) == w and ms.points_week(FRI + 169 * H) == w + 1
    assert ms.week_start(w) == FRI and ms.week_start(w + 1) == FRI + 168 * H


def test_a_market_starts_the_way_its_first_hours_leaned():
    assert ms.start_dir([0.0004, 0.0, 0.0004, -0.0001]) == -1         # RH's funding the higher one: short RH
    assert ms.start_dir([-0.0004, 0.0, -0.0004, 0.0001]) == 1
    assert ms.start_dir([0.0, 0.0]) == -1 and ms.start_dir([]) == -1   # nothing to go on: the bot's default


def test_weeks_are_counted_after_the_warm_up_and_only_when_complete():
    warm = 48
    n = warm + 168 + 168 + 100                           # warm-up, two whole weeks, a part of a third
    ts = [FRI - warm * H + (i + 1) * H for i in range(n)]              # the warm-up ends exactly at Friday 00:00
    gaps = [0.0] * n
    dirs = [-1] * n
    for i in range(warm, warm + 100):                    # week 1: 100 hours with a gap that short RH closes
        gaps[i] = 0.0005
    for i in range(warm + 168, warm + 168 + 50):         # week 2: 50 hours the other way, then the pair turns
        gaps[i] = -0.0002
    for i in range(warm + 168 + 60, n):
        dirs[i] = 1
    W = ms.weekly(ts, gaps, dirs, warm=warm)
    w1 = ms.points_week(FRI + H)
    assert sorted(W) == [w1, w1 + 1], "the warm-up and the incomplete third week are left out"
    a, b = W[w1], W[w1 + 1]
    assert (a["h"], a["boosted"], a["wrong"], a["nogap"], a["flat"], a["turns"]) == (168, 100, 0, 68, 0, 0)
    assert (b["h"], b["boosted"], b["wrong"], b["nogap"], b["turns"]) == (168, 0, 50, 118, 1)
    assert a["carry"] == pytest.approx(100 * 0.0005 / 100 * 1000)     # short RH is paid the gap, per $1,000
    assert b["carry"] == pytest.approx(-50 * 0.0002 / 100 * 1000)
    assert ms.share(a, "boosted") == pytest.approx(100 / 168)
    assert ms.value(a, 0.0) == pytest.approx(100 / 168) and ms.value(a, 1.0) == 1.0
    assert ms.value(b, 0.5) == pytest.approx(59 / 168)
    t = ms.total([a, b])
    assert (t["h"], t["boosted"], t["wrong"]) == (336, 100, 50) and t["turns"] == 0.5
    assert t["carry"] == pytest.approx((a["carry"] + b["carry"]) / 2)


def test_rank_correlation():
    assert ms.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert ms.spearman([1, 2, 3, 4], [9, 7, 5, 3]) == pytest.approx(-1.0)
    assert ms.spearman([1, 2, 2, 3], [1, 2, 2, 3]) == pytest.approx(1.0)       # ties share a rank
    assert ms.spearman([1, 2, 3, 4, 5], [2, 1, 4, 3, 5]) == pytest.approx(0.8)
    assert math.isnan(ms.spearman([1, 1, 1], [1, 2, 3])) and math.isnan(ms.spearman([1], [1]))


def wk(boosted, wrong, carry=0.0, h=168):
    return {"h": h, "boosted": boosted, "wrong": wrong, "nogap": h - boosted - wrong, "flat": 0, "unknown": 0,
            "carry": carry, "turns": 0}


def test_the_walk_forward_chooses_on_the_weeks_before_only():
    W = {s: {w: wk(20, 10) for w in range(10, 14)} for s in ("A", "B", "C", "D", "E", "F")}
    W["A"][10], W["A"][11] = wk(120, 0), wk(120, 0)      # A was the best for two weeks ...
    W["A"][12] = wk(0, 100)                              # ... and the worst in the week it was chosen for
    W["B"][12] = wk(150, 0)                              # B was nothing special before its best week
    W["C"][10] = W["C"][11] = wk(60, 0)
    rows = ms.walk_forward(W, p=0.0, train=2, k=2, fixed={"B": ["B"], "B,Z": ["B", "Z"]})
    assert [r["week"] for r in rows] == [12, 13], "a week needs its two weeks before"
    r = rows[0]
    assert r["chosen"] == ["A", "C"] and r["markets"] == 6
    assert r["picked"] == pytest.approx((0 + 20) / 2 / 168) and r["wrong"] == pytest.approx((100 + 10) / 2 / 168)
    assert r["best"] == pytest.approx((150 + 20) / 2 / 168) and r["mean"] == pytest.approx((0 + 150 + 4 * 20) / 6 / 168)
    assert r["B"] == pytest.approx(150 / 168) and r["B,Z"] is None           # a list with an unknown market: no figure
    assert rows[1]["chosen"] == ["B", "A"], "week 13 is chosen on weeks 11 and 12: B 85 hours a week, A 60, C 40"
    # a no-gap hour worth the same as a boosted one: the market with the fewest wrong hours leads
    W["D"][10] = W["D"][11] = wk(0, 0)
    assert ms.walk_forward(W, p=1.0, train=2, k=2, fixed={})[0]["chosen"] == ["A", "C"]      # A, C and D have none: by name
    W["A"][10] = wk(120, 30)
    assert ms.walk_forward(W, p=1.0, train=2, k=2, fixed={})[0]["chosen"] == ["C", "D"]


def test_a_market_with_a_week_missing_is_no_candidate_for_that_week():
    W = {s: {w: wk(20, 10) for w in range(10, 13)} for s in ("A", "B", "C", "D", "E", "F", "G")}
    W["A"][10] = W["A"][11] = wk(160, 0)
    del W["A"][11]
    rows = ms.walk_forward(W, p=0.0, train=2, k=2, fixed={})
    assert rows and all("A" not in r["chosen"] for r in rows)
    few = {s: W[s] for s in ("B", "C", "D", "E")}
    assert ms.walk_forward(few, p=0.0, train=2, k=2, fixed={}) == [], "four markets are no field to choose two from"


def test_week_to_week_persistence_needs_neighbouring_weeks():
    rng = random.Random(4)
    W = {}
    for i in range(12):
        base = 10 + 10 * i                               # each market has its own level, with a little noise
        W[f"M{i:02d}"] = {w: wk(base + rng.randint(-3, 3), 5) for w in (20, 21, 22, 24)}
    got = ms.persistence(W, lambda c: ms.share(c, "boosted"))
    assert [w for w, _, _ in got] == [21, 22], "weeks 22 and 24 are not neighbours"
    assert all(c > 0.9 and n == 12 for _, c, n in got)


def test_the_ranking_is_by_balance_over_each_markets_last_weeks():
    W = {"GOOD": {w: wk(100, 10) for w in range(5, 9)}, "NOISY": {w: wk(110, 70) for w in range(5, 9)},
         "QUIET": {w: wk(10, 0) for w in range(5, 9)}, "NEW": {w: wk(160, 0) for w in range(7, 9)}}
    W["GOOD"][8] = wk(40, 60)
    rows = ms.rank_rows(W, weeks=4)
    assert [r["sym"] for r in rows] == ["GOOD", "NOISY", "QUIET"], "a market with two weeks is not ranked on four"
    g = rows[0]
    assert g["floor"] == pytest.approx(340 / 672) and g["balance"] == pytest.approx((340 - 90) / 672)
    assert g["ceiling"] == pytest.approx(1 - 90 / 672) and g["worst"] == pytest.approx(-20 / 168)
    assert [r["sym"] for r in ms.rank_rows(W, weeks=2)][0] == "NEW"


def test_crossing_a_book_for_a_size():
    asks = [(100.0, 1.0), (101.0, 2.0), (103.0, 10.0)]
    assert ms.walk_book(asks, 50.0) == pytest.approx(100.0)
    assert ms.walk_book(asks, 302.0) == pytest.approx(302.0 / 3.0)            # 1 at 100 and 2 at 101
    assert ms.walk_book(asks, 5000.0) is None                                 # more than the levels hold


def cache_with(markets: dict[str, list[float]], hours: list[int], vol: float = 5e6) -> dict:
    return {"at": hours[-1], "markets": {e: {s: {"market_id": i, "daily_quote_token_volume": vol,
                                                 "min_initial_margin_fraction": 500}
                                             for i, s in enumerate(markets)} for e in gb.ENVS},
            "fundings": {"rh": {s: [[h, round(0.0012 + x, 6), 1.0] for h, x in zip(hours, g)] for s, g in markets.items()},
                         "mainnet": {s: [[h, 0.0012, 1.0] for h in hours] for s in markets}}}


def test_the_tool_ranks_its_cache_and_prints_config_lines(tmp_path, monkeypatch, capsys):
    weeks = 7
    hours = [FRI - weeks * 168 * H + (i + 1) * H for i in range(weeks * 168)]       # whole points weeks, to Friday 00:00
    rng = random.Random(8)
    def leaning(share, sign):                            # noqa: E306 - `share` of the hours have a gap of one sign
        return [sign * 0.0003 if rng.random() < share else 0.0 for _ in hours]
    markets = {"UP": leaning(0.6, 1), "DOWN": leaning(0.5, -1), "MILD": leaning(0.2, 1), "RARE": leaning(0.03, 1),
               "FLIP": [(0.0003 if (i // 30) % 2 else -0.0003) for i in range(len(hours))], "MID": leaning(0.35, -1)}
    data = cache_with(markets, hours)
    data["markets"]["rh"]["RARE"]["daily_quote_token_volume"] = 1e3                # under --min-volume
    cache = tmp_path / "f.json"
    cache.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(gb, "CACHE", cache)

    W, now = ms.build(data, 48, 6, 250_000.0)
    assert sorted(W) == ["DOWN", "FLIP", "MID", "MILD", "UP"] and len(W["UP"]) == weeks - 2      # two weeks of warm-up
    assert now["UP"] == -1 and now["DOWN"] == 1 and now["MID"] == 1
    up = ms.total(list(W["UP"].values()))
    assert ms.share(up, "boosted") == pytest.approx(0.6, abs=0.05) and up["wrong"] == 0 and up["turns"] == 0
    down = ms.total(list(W["DOWN"].values()))
    assert ms.share(down, "boosted") == pytest.approx(0.5, abs=0.05) and down["wrong"] == 0, \
        "a market that leans the other way is started long RH"

    assert ms.main(["--weeks", "4"]) == 0
    out = capsys.readouterr().out
    lines = [l.split()[0] for l in out.splitlines() if l[:4].strip() in ("UP", "DOWN", "MILD", "FLIP", "MID")]
    assert lines[:3] == ["UP", "DOWN", "MID"] and "RARE" not in out
    assert "markets: [UP, DOWN]" in out and "directions: {UP: -1, DOWN: 1}" in out
    assert ms.main(["--weeks", "9"]) == 1 and "complete points weeks" in capsys.readouterr().out
    assert ms.main(["--walk", "--fixed", "UP;MILD,FLIP"]) == 0
    out = capsys.readouterr().out
    assert "Rank correlation" in out and "Walk-forward" in out and "UP" in out and "the picks" in out
    assert dn_gap.replay(markets["UP"], -1, 48, 6)[-1] == now["UP"]
