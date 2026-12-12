"""Audit 13 Dec (b), angle gap: the hourly Hedge-boost rule (dn.boost.auto) after a restart.

Each test asserts the CORRECT behaviour and fails on the code as it stands (branch aud6-dec13, c9979b1)."""
from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # tests/ (dn_fixtures, test_dn_gap)

from dn_fixtures import Clock, build_pair                            # noqa: E402
from test_dn_gap import HOUR0, gap_cfg                               # noqa: E402

from lbot.dn_app import DnApp                                        # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX                  # noqa: E402

H = 3600


def _rows(gaps: dict[int, float], hours):
    """Settled rows of both exchanges for `hours`: the primary settles 0.0010 + gap, the hedge 0.0010."""
    tx = {h: (0.0010 + gaps.get(h, 0.0), 80000.0 * (0.0010 + gaps.get(h, 0.0)) / 100.0) for h in hours}
    hl = {h: (0.0010, 80000.0 * 0.0010 / 100.0) for h in hours}
    return tx, hl


def _cfg(root):
    """BTC on the hourly rule as the three run configs have it: window 48 h, lead 6, settled funding, paper.resume."""
    cfg = gap_cfg(root, {"BTC": 1}, window_h=48, lead=6)
    cfg["paper"] = {**(cfg.get("paper") or {}), "resume": True}
    return cfg


def test_a_restart_after_a_long_stop_reads_enough_history_to_count_the_first_hours_window(tmp_path):
    """LOW. After a stop longer than 172 h (about 7 days) the first read of settled funding is too short for the
    rule's window, so the hours run through at the restart are counted on part of their window and the direction can
    come out different from a process that never stopped.

    What is wrong: DnApp._settled_depth (lbot/dn_app.py:745-748) reads max(window_h + 168, owed) + 2 hours on the
    first read after a start, owed being the hours since the saved funding hour. PairController._gap_decide
    (delta_neutral.py:2662-2679) then runs every hour after the saved gap_hour through the count, each over the
    window_h hours that end with it. The first of those hours needs the window_h - 1 hours BEFORE the saved hour, but
    the read reaches back only max(window_h + 168, owed) + 2 hours: with window_h 48 that is short once owed > 172,
    and up to 46 hours of each early window are missing and count as "no gap". The count is
    path-dependent (inside the lead the direction stays where it was), so the gap can last until the next clear lead.
    docs/delta-neutral.md section 11 promises: "hours missed while the bot was down are run through one by one, so it
    decides as if it had been running".

    Sequence: the bot (BTC, window 48 h, lead 6, as the three run configs) holds LONG primary; 6 hours with the
    primary's funding the higher one lie 25-30 h before the stop; the laptop is off for 200 h; the first hour after
    the stop also has the primary higher. A process left running counts +7 and turns SHORT primary; the restarted
    one counts +1 and stays LONG, and both then see no gap for days.

    Fix: read owed + window_h (+ the margin) hours on the first read: max(window_h + 168, owed + window_h) + 2."""
    cfg = _cfg(tmp_path / "a")
    t0 = HOUR0                                         # the last hour the stopped bot looked at
    gaps = {t0 - k * H: 0.0004 for k in range(25, 31)}   # 6 hours, primary higher: a lead of +6, not enough
    gaps[t0 + H] = 0.0004                              # the first hour after the stop: +7 with the six
    t1 = t0 + 200 * H                                  # the change of hour the restarted bot starts at
    span = range(t0 - 400 * H, t1 + H, H)

    # A: a process that never stopped, fed hour by hour
    clock_a = Clock(float(span[0]) + 60.0)
    a, *_ = build_pair(tmp_path / "a", clock_a, cfg, carry=0.0)
    tx, hl = _rows(gaps, span)
    for h in span:
        clock_a.t = float(h) + 60.0
        a.note_settled(TX, "BTC", {h: tx[h]})
        a.note_settled(HEDGE, "BTC", {h: hl[h]})
        a._settle(clock_a())
    assert a.planner.boost["BTC"] == -1                # it turned at t0 + 1 h (+7 > 6) and stayed

    # B: the same until t0, then stopped (its state saved at t0), started again at t1
    cfg_b = _cfg(tmp_path / "b")
    clock_b = Clock(float(span[0]) + 60.0)
    b, *_ = build_pair(tmp_path / "b", clock_b, cfg_b, carry=0.0)
    for h in range(span[0], t0 + H, H):
        clock_b.t = float(h) + 60.0
        b.note_settled(TX, "BTC", {h: tx[h]})
        b.note_settled(HEDGE, "BTC", {h: hl[h]})
        b._settle(clock_b())
    assert b.planner.boost["BTC"] == 1 and b.gap_hour["BTC"] == t0
    b._funding_hour = t0 // H                          # the funding stage had noted the hour that ended at t0
    b.save_state()

    clock_b.t = float(t1) + 20.0                       # dn_app reads 20 s after the change of hour
    again, *_ = build_pair(tmp_path / "b", clock_b, cfg_b, carry=0.0)
    assert again.gap_hour["BTC"] == t0 and again._funding_hour == t0 // H
    depth = DnApp._settled_depth(types.SimpleNamespace(ctl=again, cfg=cfg_b), t1)
    since = t1 - depth * H                             # what _read_settled asks /api/v1/fundings for
    got = [h for h in span if since <= h <= t1]
    again.note_settled(TX, "BTC", {h: tx[h] for h in got})
    again.note_settled(HEDGE, "BTC", {h: hl[h] for h in got})
    again._settle(clock_b())
    assert again.gap_hour["BTC"] == t1
    assert again.planner.boost["BTC"] == a.planner.boost["BTC"], (
        f"after {(t1 - t0) // H} h down the first read went back {depth} h: the window of the first hour run "
        f"through lost {max(0, (since - (t0 + H - 47 * H)) // H)} h, so the restarted bot holds "
        f"{again.planner.boost['BTC']:+d} where a bot that never stopped holds {a.planner.boost['BTC']:+d}")
