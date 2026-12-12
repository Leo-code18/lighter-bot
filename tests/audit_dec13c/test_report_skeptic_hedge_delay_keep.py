"""13 Dec audit 6, skeptic of angle "report": cases that must KEEP passing when report-1 and report-3 are fixed.

report-1's fix hint takes the hedge venue's rounding from the `hedge` record as |net| - sz. That is the step rounding
only when the hedge was not cut to one slice (risk.max_order_usd, 300 by default; _hedge sends at most 0.98 of it).
When a burst of primary fills makes the net larger than one slice, |net| - sz is the next slice, not a rounding: a lot
left with that remainder still waits for the next hedge slice, and must not be booked at the first one (that would
make the report's hedge delay look better than it was).

report-3's fix (sync the queue to the `resume` record's units) must leave alone a naked fill that the restart kept:
its hedge came after the restart and its wait includes the downtime (12 Dec test_a_resumed_restart_stays_inside_the_run
_and_its_hedge_delay_counts, here with the `resume` record the real bot writes).

Both pass at 4ac595b.
"""
from __future__ import annotations

import pytest

from lbot.strategies.dn_report import _hedge_delays, analyse

T0 = 1797000000.0


def _start(dt=0.0, resumed=False, down_s=None):
    return {"t": T0 + dt, "kind": "start", "resumed": resumed, "run_started": T0, "down_s": down_s}


def _fill(dt, leg, side, sz, px=47000.0, sym="BTC", pos=None):
    r = {"t": T0 + dt, "kind": "fill", "leg": leg, "sym": sym, "side": side, "px": px, "sz": sz, "fee": 0.0,
         "maker": leg == "txflow", "cid": int((T0 + dt) * 1000)}
    if pos is not None:
        r["pos"] = pos
    return r


def _hedge(dt, net, sz, side, sym="BTC"):
    return {"t": T0 + dt, "kind": "hedge", "sym": sym, "net": net, "side": side, "sz": sz, "tif": "ioc",
            "why": "mode taker", "ok": True, "detail": "accepted"}


def test_report_skeptic_a_sliced_hedge_remainder_still_waits_for_its_own_slice():
    # three $188 primary sells in 0.08 s; the first is hedged alone, the other two ($376) are more than one hedge
    # slice ($294 at 47,000: 0.00625 BTC), so the hedge sends 0.00625 and the rest, 0.00175 BTC ($82), a second later
    recs = [
        _start(),
        _fill(0.000, "txflow", "sell", 0.004),
        _hedge(0.001, -0.004, 0.004, "buy"),
        _fill(0.050, "txflow", "sell", 0.004),
        _fill(0.080, "txflow", "sell", 0.004),
        _fill(0.500, "hedge", "buy", 0.004, px=47010.0),           # the first fill
        _hedge(1.500, -0.008, 0.00625, "buy"),                     # one slice: |net| - sz = 0.00175 is NOT a rounding
        _fill(2.000, "hedge", "buy", 0.00625, px=47010.0),         # the second fill and 0.00225 of the third
        _hedge(3.000, -0.00175, 0.00175, "buy"),
        _fill(3.500, "hedge", "buy", 0.00175, px=47010.0),         # the rest of the third fill
        {"t": T0 + 3.501, "kind": "hedged", "sym": "BTC", "after_s": 3.5},
    ]
    assert sorted(_hedge_delays(recs)) == pytest.approx([0.5, 1.95, 3.42], abs=0.005)
    assert analyse(recs)["hedge_delay_max_s"] == pytest.approx(3.42, abs=0.005)


def test_report_skeptic_a_naked_fill_the_restart_kept_still_counts_its_downtime():
    recs = [
        _start(),
        _fill(60.0, "txflow", "sell", 0.01, pos=-0.01),           # saved at +60.2 with the net naked; crash at +60.3
        _start(600.0, resumed=True, down_s=540),
        {"t": T0 + 600.4, "kind": "resume", "down_s": 540, "equity": {"txflow": 250.0, "hedge": 250.0},
         "units": {"txflow": {"BTC": -0.01}, "hedge": {"BTC": 0.0}}, "run_started": T0},
        _hedge(600.5, -0.01, 0.01, "buy"),
        _fill(700.0, "hedge", "buy", 0.01, pos=0.01),
        {"t": T0 + 700.0, "kind": "hedged", "sym": "BTC", "after_s": 99.5},
    ]
    assert analyse(recs)["hedge_delay_max_s"] == pytest.approx(640.0)
