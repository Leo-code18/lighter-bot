"""13 Dec audit 6, angle report (the end-of-week report rehearsed on copies of the three running journals).

report-1: `_hedge_delays` (dn_report.py) keeps a primary lot open while a residue SMALLER THAN THE HEDGE VENUE'S SIZE
STEP is left on it. The hedge order is rounded down to that step (the journal's `hedge` record shows it: net 0.1091,
sz 0.109), so the lot can never be covered by its own hedge. When more primary fills follow in the same episode (no
`hedged` record in between), the NEXT hedge fill takes the residue first and the lot's wait is booked at that later
fill. The docstring says a partly covered lot "waited until the last hedge fill that covered part of it", but that
rule is only applied at a `hedged` record.

Real sequence, stocks run, NVDA turn of 12 Dec 04:01 local (dn-20261211.jsonl, times relative):
    51.847 primary buy 0.1091   51.848 hedge IOC sell 0.109 (net 0.1091, step 0.001)
    51.854 primary buy 0.1381   51.929 primary buy 0.1496   52.200 primary buy 0.157   52.318 primary buy 0.4057
    52.319 hedge fill 0.109     (covers the first fill but 0.0001 NVDA, $0.013)
    53.100 hedge IOC sell 0.85  53.611 hedge fill 0.85    53.612 hedged
The first fill was hedged after 0.472 s; the report books 1.764 s (53.611 - 51.847). On the real stocks journal
(42 primary fills) this moves the printed median hedge delay from 0.753 s to 1.004 s and the max from 1.757 s to
1.764 s. Display only, in the pessimistic direction.
"""
from __future__ import annotations

import pytest

from lbot.strategies.dn_report import _hedge_delays, analyse

T0 = 1797019311.0          # 11 Dec 2026 20:01:51 UTC (12 Dec 04:01:51 local)


def _start():
    return {"t": T0 - 600.0, "kind": "start", "resumed": False, "run_started": T0 - 600.0, "down_s": None}


def _fill(dt, leg, side, sz, px, sym="NVDA"):
    return {"t": T0 + dt, "kind": "fill", "leg": leg, "sym": sym, "side": side, "px": px, "sz": sz, "fee": 0.0,
            "maker": leg == "txflow", "cid": int((T0 + dt) * 1000)}


def _hedge(dt, net, sz, side, sym="NVDA"):
    return {"t": T0 + dt, "kind": "hedge", "sym": sym, "net": net, "side": side, "sz": sz, "tif": "ioc",
            "why": "mode taker", "ok": True, "detail": "accepted"}


def _nvda_turn():
    return [
        _start(),
        _fill(0.847, "txflow", "buy", 0.1091, 128.54),
        _hedge(0.848, 0.1091, 0.109, "sell"),                 # rounded down to the hedge venue's 0.001 step
        _fill(0.854, "txflow", "buy", 0.1381, 128.54),
        _fill(0.929, "txflow", "buy", 0.1496, 128.54),
        _fill(1.200, "txflow", "buy", 0.157, 128.54),
        _fill(1.318, "txflow", "buy", 0.4057, 128.54),
        _fill(1.319, "hedge", "sell", 0.109, 128.537),         # the first fill's hedge, 0.0001 short of it
        _hedge(2.100, 0.8505, 0.85, "sell"),
        _fill(2.611, "hedge", "sell", 0.85, 128.537),          # the other four
        {"t": T0 + 2.612, "kind": "hedged", "sym": "NVDA", "after_s": 1.76},
    ]


def test_report_hedge_delay_a_step_residue_does_not_extend_the_wait_to_the_next_hedge():
    d = sorted(_hedge_delays(_nvda_turn()))
    # true waits: 0.472 (first fill), 1.293, 1.411, 1.682, 1.757. Now the first one reads 1.764
    assert d[0] == pytest.approx(0.472, abs=0.01), d


def test_report_hedge_delay_median_of_the_real_nvda_turn():
    a = analyse(_nvda_turn())
    assert a["hedge_delay_med_s"] == pytest.approx(1.411, abs=0.01), a["hedge_delay_med_s"]   # now 1.682
    assert a["hedge_delay_max_s"] == pytest.approx(1.757, abs=0.005), a["hedge_delay_max_s"]  # now 1.764


def test_report_hedge_delay_a_step_residue_with_a_slow_second_hedge():
    """The same rule where it shows: the first fill is hedged in 0.5 s, the second fill's hedge takes 2.9 s, and the
    first fill is reported as waiting 3.0 s."""
    recs = [
        _start(),
        _fill(0.0, "txflow", "sell", 0.01001, 47000.0, sym="BTC"),
        _hedge(0.001, -0.01001, 0.010, "buy", sym="BTC"),
        _fill(0.1, "txflow", "sell", 0.02, 47000.0, sym="BTC"),
        _fill(0.5, "hedge", "buy", 0.010, 47010.0, sym="BTC"),    # the first fill, but 0.00001 BTC ($0.47)
        _hedge(0.6, -0.02001, 0.020, "buy", sym="BTC"),
        _fill(3.0, "hedge", "buy", 0.020, 47010.0, sym="BTC"),
        {"t": T0 + 3.001, "kind": "hedged", "sym": "BTC", "after_s": 2.9},
    ]
    a = analyse(recs)
    assert sorted(_hedge_delays(recs)) == pytest.approx([0.5, 2.9], abs=0.01)
    assert a["hedge_delay_max_s"] == pytest.approx(2.9, abs=0.01)                               # now 3.0
