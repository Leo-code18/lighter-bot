"""13 Dec audit, angle jrnl (evidence from the live journals): the report's hedge delay.

dn_report.analyse pairs each primary (TxFlow) fill with the FIRST LATER hedge fill on the same market, whatever that
hedge fill covered. When primary fills come in a burst while a hedge IOC is in flight, the hedge fill that answers the
first fills is also paired with the later fills, which in fact wait for the NEXT hedge. The report then prints a
hedge_delay_max_s (and median) shorter than what the pair really waited.

Real sequence, stocks run, GOOGL entry after the 12 Dec 10:00 UTC turn (journal dn-20261212.jsonl, times UTC):
    10:12:04.517 fill txflow buy 0.0676 / 0.0687      10:12:04.519 hedge IOC sell 0.1363 (the first two fills)
    10:12:04.520 fill txflow buy 0.1062               10:12:05.130 hedge fill 0.1363
    10:12:04.527 fill txflow buy 0.1177               10:12:05.639 hedge IOC sell 0.5041 (the other four)
    10:12:04.539 fill txflow buy 0.0955               10:12:06.170 hedge fill 0.5041
    10:12:04.862 fill txflow buy 0.1847
The 0.1062 fill of 04.520 was hedged by the 06.170 fill: 1.65 s. The report pairs EVERY fill of the burst with the
05.130 hedge fill (0.27 to 0.61 s), so the burst's real waits of 1.31 to 1.65 s never show. The ledger and the `hedged`
records are right; only these two rows are off.
"""
from __future__ import annotations

from lbot.strategies.dn_report import analyse

T0 = 1797070324.0      # 12 Dec 2026 10:12:04 UTC


def _fill(dt: float, leg: str, side: str, sz: float, px: float) -> dict:
    return {"t": T0 + dt, "kind": "fill", "leg": leg, "sym": "GOOGL", "side": side, "px": px, "sz": sz, "fee": 0.0,
            "maker": leg == "txflow", "cid": 1}


def _burst() -> list[dict]:
    return [
        {"t": T0 - 100.0, "kind": "start", "resumed": False, "run_started": T0 - 100.0},
        _fill(0.517, "txflow", "buy", 0.0676, 271.56),
        _fill(0.517, "txflow", "buy", 0.0687, 271.56),
        _fill(0.520, "txflow", "buy", 0.1062, 271.56),
        _fill(0.527, "txflow", "buy", 0.1177, 271.56),
        _fill(0.539, "txflow", "buy", 0.0955, 271.56),
        _fill(0.862, "txflow", "buy", 0.1847, 271.56),
        _fill(1.130, "hedge", "sell", 0.1363, 271.54),     # covers the first two primary fills only
        _fill(2.170, "hedge", "sell", 0.5041, 271.54),     # covers the other four
    ]


def test_jrnl_hedge_delay_follows_the_hedge_that_covered_the_fill():
    a = analyse(_burst())
    # the 0.1062 fill at .520 waited for the hedge fill at 2.170: 1.65 s. Now reported as 0.613 (0.517 -> 1.130)
    assert abs(a["hedge_delay_max_s"] - 1.65) < 0.01, a["hedge_delay_max_s"]


def test_jrnl_hedge_delay_median_of_a_burst():
    a = analyse(_burst())
    # true waits: 0.613, 0.613, 1.650, 1.643, 1.631, 1.308 -> median 1.4695. Now every fill is paired with 1.130: 0.61
    assert a["hedge_delay_med_s"] > 1.0, a["hedge_delay_med_s"]
