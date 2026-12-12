"""13 Dec audit 6, angle report (the end-of-week report rehearsed on copies of the three running journals).

report-3: a primary fill that a resumed restart ROLLED BACK stays in `_hedge_delays`' queue for the rest of the run.
Paper saves its accounts within 2 s of a fill; a crash inside those 2 s brings the run back without that fill, while
the journal (append-only) keeps it. The restored position has no naked net, so no hedge and no `hedged` record ever
answer that lot. The next hedge fill of the same side, hours later, covers it first (first in, first out) and the
report prints a hedge delay of hours. The `resume` record written at every resumed start already holds the restored
units per leg and market, so the report can tell a rolled-back fill (the restored net does not hold it) from one whose
hedge came after the restart (it does: 12 Dec test_a_resumed_restart_stays_inside_the_run_and_its_hedge_delay_counts).

None of the three running journals has one: at all 30 `resume` records the restored units equal the last journalled
`pos` of every leg and market.
"""
from __future__ import annotations

import pytest

from lbot.strategies.dn_report import analyse

T0 = 1797000000.0


def _fill(dt, leg, side, sz, pos, px=47000.0):
    return {"t": T0 + dt, "kind": "fill", "leg": leg, "sym": "BTC", "side": side, "px": px, "sz": sz, "fee": 0.0,
            "maker": leg == "txflow", "cid": int((T0 + dt) * 1000), "pos": pos}


def _journal():
    return [
        {"t": T0, "kind": "start", "resumed": False, "run_started": T0, "down_s": None},
        _fill(60.0, "txflow", "sell", 0.01, -0.01),
        _fill(60.5, "hedge", "buy", 0.01, 0.01),
        {"t": T0 + 60.5, "kind": "hedged", "sym": "BTC", "after_s": 0.5},
        # the state is saved at +99; this fill is journalled at +100 and the process dies at +101, before the next save
        _fill(100.0, "txflow", "sell", 0.01, -0.02),
        {"t": T0 + 160.0, "kind": "start", "resumed": True, "run_started": T0, "down_s": 61},
        {"t": T0 + 160.4, "kind": "resume", "down_s": 61, "equity": {"txflow": 250.0, "hedge": 250.0},
         "units": {"txflow": {"BTC": -0.01}, "hedge": {"BTC": 0.01}}, "run_started": T0},   # without that fill
        # two hours later, the next entry slice and its hedge
        _fill(7300.0, "txflow", "sell", 0.01, -0.02),
        _fill(7300.5, "hedge", "buy", 0.01, 0.02),
        {"t": T0 + 7300.5, "kind": "hedged", "sym": "BTC", "after_s": 0.5},
    ]


def test_report_a_fill_the_restart_rolled_back_is_not_paired_with_a_later_hedge():
    a = analyse(_journal())
    # every hedge followed its fill in 0.5 s; now the max reads 7200.5 s (the rolled-back fill of +100 s is paired
    # with the hedge of +7300.5 s)
    assert a["hedge_delay_max_s"] == pytest.approx(0.5, abs=0.01), a["hedge_delay_max_s"]
