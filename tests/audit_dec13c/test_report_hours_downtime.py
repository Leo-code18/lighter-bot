"""13 Dec audit 6, angle report (the end-of-week report rehearsed on copies of the three running journals).

report-2: the hours of ONE run that continued through restarts depend on the view, and neither equals the time the
bot ran. analyse() takes, for the default view, the run's whole span (first record to last), so the downtime between
its processes counts as run time; for --all, each process's own span (its first record to its LAST record), so the
time between a process's last record (the 5-minute ledger) and its end is dropped. The `start` record of every resumed
restart carries `down_s`, so the run time is known: span minus the downtimes.

Real BTC run at 05:10 local on 13 Dec (12 resumed restarts, down_s adding up to 1,271 s): default view 46.4 h,
--all 45.8 h, the ledger's own `hours` 46.10 h (= span 46.45 h - 0.35 h down). Display only.
"""
from __future__ import annotations

import pytest

from lbot.strategies.dn_report import analyse

T0 = 1796942302.0          # 11 Dec 2026 06:38:22 local


def _led(t, hours):
    return {"t": T0 + t, "kind": "ledger", "epoch": 1796601600.0, "tx_fills": 0, "tx_volume": 0.0, "hl_fills": 0,
            "hl_volume": 0.0, "tx_fees": 0.0, "hl_fees": 0.0, "funding_tx": 0.0, "funding_hl": 0.0,
            "legging_cost": 0.0, "cost_usd": 0.0, "hours": hours, "avg_oi_usd": 700.0}


def _run():
    """Process 1 runs 0-3600 s (last ledger record at 3300 s), is down 600 s, process 2 runs 4200-7800 s."""
    recs = [{"t": T0, "kind": "start", "resumed": False, "run_started": T0, "down_s": None}]
    recs += [_led(k * 300.0, k * 300.0 / 3600) for k in range(1, 12)]                    # up to 3300 s
    recs.append({"t": T0 + 4200.0, "kind": "start", "resumed": True, "run_started": T0, "down_s": 600})
    recs += [_led(4200.0 + k * 300.0, (3600.0 + k * 300.0) / 3600) for k in range(1, 13)]  # up to 7800 s, 2.0 h
    return recs


def test_report_hours_of_a_resumed_run_leave_its_downtime_out():
    a = analyse(_run())
    assert a["ledger"]["hours"] == pytest.approx(2.0)
    assert a["hours"] == pytest.approx(2.0, abs=0.02), a["hours"]          # now 2.167: the 600 s down counted


def test_report_hours_of_the_same_run_are_the_same_in_the_all_view():
    a, b = analyse(_run()), analyse(_run(), all_runs=True)
    assert b["hours"] == pytest.approx(a["hours"], abs=0.02), (a["hours"], b["hours"])   # now 2.167 vs 1.917
    assert b["hours"] == pytest.approx(2.0, abs=0.02), b["hours"]          # now 1.917: 300 s of running dropped
