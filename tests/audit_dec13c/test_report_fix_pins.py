"""13 Dec audit 6, the fixes of report-1, report-2 and report-3 in lbot/strategies/dn_report.py: neighbouring cases
that must keep working. Synthetic journals only."""
from __future__ import annotations

import json

import pytest

from lbot.strategies import dn_report as R

T0 = 1797000000.0


def _start(dt=0.0, resumed=False, down_s=None):
    return {"t": T0 + dt, "kind": "start", "resumed": resumed, "run_started": T0, "down_s": down_s}


def _fill(dt, leg, side, sz, sym="BTC", px=47000.0):
    return {"t": T0 + dt, "kind": "fill", "leg": leg, "sym": sym, "side": side, "px": px, "sz": sz, "fee": 0.0,
            "maker": leg == "txflow", "cid": int((T0 + dt) * 1000)}


def _hedge(dt, net, sz, side, sym="BTC"):
    return {"t": T0 + dt, "kind": "hedge", "sym": sym, "net": net, "side": side, "sz": sz, "tif": "ioc",
            "why": "mode taker", "ok": True, "detail": "accepted"}


def _hedged(dt, sym="BTC"):
    return {"t": T0 + dt, "kind": "hedged", "sym": sym, "after_s": 0.5}


def _resume(dt, tx, hl, sym="BTC", down_s=60):
    return {"t": T0 + dt, "kind": "resume", "down_s": down_s, "equity": {"txflow": 250.0, "hedge": 250.0},
            "units": {"txflow": {sym: tx}, "hedge": {sym: hl}}, "run_started": T0}


def test_hedge_step_is_the_finest_decimal_of_the_runs_hedge_records():
    run = [_hedge(0, 0.1091, 0.109, "sell", sym="NVDA"), _hedge(1, 0.85, 0.85, "sell", sym="NVDA"),
           _hedge(2, 22.43, 22.0, "sell", sym="XRP"), _hedge(3, 120.0, 120.0, "sell", sym="XRP"),
           _hedge(4, 0.00076, 0.00076, "sell")]
    assert R._hedge_steps(run) == {"NVDA": pytest.approx(0.001), "XRP": 1.0, "BTC": pytest.approx(1e-5)}
    assert R._hedge_steps([_fill(0, "hedge", "buy", 0.1)]) == {}        # no `hedge` record: no residue rule


def test_a_step_residue_is_booked_once_and_still_taken_first_by_the_next_hedge_fill():
    """The booked residue stays in the queue (it is in the net): the next hedge fill takes it first and books
    nothing for it, and the `hedged` record does not book it again."""
    recs = [_start(), _fill(0.0, "txflow", "buy", 0.1091, sym="NVDA"), _hedge(0.001, 0.1091, 0.109, "sell", "NVDA"),
            _fill(0.5, "hedge", "sell", 0.109, sym="NVDA"),                                 # residue 0.0001: 0.5 s
            _fill(10.0, "txflow", "buy", 0.2009, sym="NVDA"), _hedge(10.001, 0.201, 0.201, "sell", "NVDA"),
            _fill(10.7, "hedge", "sell", 0.201, sym="NVDA"),                                # takes the 0.0001 first
            _hedged(10.7, "NVDA")]
    assert sorted(R._hedge_delays(recs)) == pytest.approx([0.5, 0.7], abs=1e-6)


def test_a_rolled_back_fill_after_dust_of_its_own_side_is_not_paired_with_a_later_hedge():
    """report-3 where the net still held dust when the fill came: XRP's hedge step is 1 unit, so the entry left
    -0.43 XRP that no hedge was sent for. The restored net (-0.43) is that dust, not the rolled-back fill: cutting the
    queue only down to the restored net would leave a 0.43 lot of the lost fill for the next hedge, hours later."""
    recs = [_start(), _fill(0.0, "txflow", "sell", 22.43, sym="XRP", px=0.76),
            _hedge(0.001, -22.43, 22.0, "buy", "XRP"), _fill(0.5, "hedge", "buy", 22.0, sym="XRP", px=0.76),
            _hedged(0.5, "XRP"),
            _fill(100.0, "txflow", "sell", 10.0, sym="XRP", px=0.76),          # journalled, lost by the restart
            _start(160.0, resumed=True, down_s=61), _resume(160.4, -22.43, 22.0, sym="XRP", down_s=61),
            _fill(7300.0, "txflow", "sell", 10.0, sym="XRP", px=0.76), _hedge(7300.001, -10.43, 10.0, "buy", "XRP"),
            _fill(7300.5, "hedge", "buy", 10.0, sym="XRP", px=0.76), _hedged(7300.5, "XRP")]
    assert sorted(R._hedge_delays(recs)) == pytest.approx([0.5, 0.5], abs=1e-6)


def test_a_rolled_back_hedge_fill_does_not_cut_a_kept_fill_at_the_next_restart():
    """A hedge fill the restart rolled back is hedged again; the next restart must still keep a naked fill it
    restored (its wait counts the downtime)."""
    recs = [_start(), _fill(60.0, "txflow", "sell", 0.01), _fill(60.5, "hedge", "buy", 0.01), _hedged(60.5),
            _start(200.0, resumed=True, down_s=139), _resume(200.2, -0.01, 0.0),   # the hedge fill was lost
            _fill(200.5, "hedge", "buy", 0.01), _hedged(200.5),                      # hedged again
            _fill(1000.0, "txflow", "buy", 0.01),                                    # an exit's primary fill, kept
            _start(1600.0, resumed=True, down_s=540), _resume(1600.4, 0.0, 0.01, down_s=540),
            _fill(1700.0, "hedge", "sell", 0.01), _hedged(1700.0)]
    assert sorted(R._hedge_delays(recs)) == pytest.approx([0.5, 700.0], abs=1e-6)


def test_a_resume_record_without_units_changes_nothing():
    base = [_start(), _fill(60.0, "txflow", "sell", 0.01), _start(600.0, resumed=True, down_s=540)]
    tail = [_fill(700.0, "hedge", "buy", 0.01), _hedged(700.0)]
    bare = {"t": T0 + 600.4, "kind": "resume", "down_s": 540, "run_started": T0}
    assert R._hedge_delays(base + [bare] + tail) == R._hedge_delays(base + tail) == pytest.approx([640.0])


def test_run_hours_count_at_most_the_gap_before_a_resumed_start():
    """report-2: down_s is the time since the last state save; it never takes more than the gap in the journal
    (a save that kept failing while the bot ran and journalled)."""
    recs = [_start(), {"t": T0 + 3300.0, "kind": "status"}, _start(4200.0, resumed=True, down_s=5000),
            {"t": T0 + 7800.0, "kind": "status"}]
    a = R.analyse(recs)
    assert a["hours"] == pytest.approx((7800 - 900) / 3600) and a["span_h"] == pytest.approx(7800 / 3600)
    assert R.analyse(recs, all_runs=True)["hours"] == pytest.approx(a["hours"])


def test_report_headers_print_the_running_hours_next_to_the_span(tmp_path, capsys):
    recs = [_start(), {"t": T0 + 3300.0, "kind": "status"}, _start(4200.0, resumed=True, down_s=600),
            {"t": T0 + 7800.0, "kind": "status"}]
    (tmp_path / "dn-1.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    assert R.report_cli(str(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "(2.2 h from its start to its last record, 2.0 h of them running: the downtime of its 1 resumed" in out
    assert R.report_cli(str(tmp_path), all_runs=True) == 0
    out = capsys.readouterr().out
    assert "2.0 h running: each run's span less the downtime its restarts journalled; 2.2 h with that downtime" in out
