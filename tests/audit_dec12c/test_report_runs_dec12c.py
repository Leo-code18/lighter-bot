"""12 Dec audit 2, fixes for clock-4, journal-1 and journal-2 in lbot/strategies/dn_report.py: the neighbouring
cases that must keep working. Synthetic journals only."""
from __future__ import annotations

import json

import pytest

from lbot import dn
from lbot.strategies import dn_report as R

DAY = 86400.0
MON = 1797206400.0           # Monday 14 Dec 2026 00:00 UTC
OLD = MON - 7 * DAY           # the week that ends there
T0 = MON - 2 * DAY            # Saturday 12 Dec: a fresh run


def _start(t, resumed, run_started=T0):
    r = {"t": t, "kind": "start", "resumed": resumed, "run_started": run_started, "mode": "paper"}
    if not resumed:
        r["fresh_why"] = "no saved run"
    return r


def _fill(t, leg, sz=0.01, px=100000.0):
    return {"t": t, "kind": "fill", "leg": leg, "sym": "BTC", "side": "sell" if leg == "txflow" else "buy",
            "px": px, "sz": sz, "fee": 0.0, "maker": leg == "txflow", "cid": int(t * 100), "pos": 0.0}


def _fund(t, usd, hour, leg="txflow"):
    return {"t": t, "kind": "funding", "leg": leg, "sym": "BTC", "usd": usd, "settled": True, "hour": hour}


def _led(t, epoch, kind="ledger", **kw):
    r = {"t": t, "kind": kind, "epoch": epoch, "tx_fills": 0, "tx_volume": 0.0, "hl_fills": 0, "hl_volume": 0.0,
         "tx_fees": 0.0, "hl_fees": 0.0, "funding_tx": 0.0, "funding_hl": 0.0, "legging_cost": 0.0,
         "cost_usd": 0.0, "hours": 1.0, "avg_oi_usd": 0.0}
    r.update(kw)
    return r


def _write(folder, files):
    for name, recs in files.items():
        (folder / name).write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")


def test_a_resumed_restart_stays_inside_the_run_and_its_hedge_delay_counts():
    """journal-2's fix must not cut at a `resumed: true` start: a restart between a fill and its hedge is a real
    delay, and the run's fills before the restart still count."""
    recs = [_start(T0, False), _fill(T0 + 60, "txflow"), _start(T0 + 600, True), _fill(T0 + 700, "hedge"),
            _fund(T0 + 3600, 0.01, int(T0 + 3600)), _fund(T0 + 3601, 0.01, int(T0 + 3600))]   # booked twice
    a = R.analyse(recs)
    assert a["runs"] == a["runs_total"] == 1 and a["restarts"] == 1
    assert a["tx_fills"] == 1 and a["hl_fills"] == 1
    assert a["hedge_delay_max_s"] == pytest.approx(640.0)
    assert a["funding_usd"] == pytest.approx(0.01)                 # funding-1's de-dup still holds in the run
    assert a["hours"] == pytest.approx(3601 / 3600)
    assert a["run_start"] == T0


def test_older_journals_with_no_run_marker_keep_the_whole_folder_view():
    """Start records written before the `resumed` field existed are not run boundaries: no cut, as before."""
    recs = [{"t": T0, "kind": "start", "mode": "paper"}, _fill(T0 + 60, "txflow"),
            {"t": T0 + DAY, "kind": "start", "mode": "paper"}, _fill(T0 + DAY + 60, "txflow")]
    a = R.analyse(recs)
    assert a["tx_fills"] == 2 and a["runs"] == 1 and a["run_start"] is None and a["unmarked"]
    # review E: hours of a block with no run marker are each process's own span (60 s each), not the day between
    # them (was (DAY + 60) / 3600, which counted the downtime as run time)
    assert a["hours"] == pytest.approx(2 * 60 / 3600)


def test_records_before_the_first_marked_run_are_left_out_by_default_and_counted_by_all():
    old = [{"t": T0 - 5 * DAY, "kind": "start", "mode": "paper"}, _fill(T0 - 5 * DAY + 60, "txflow"),
           _led(T0 - 5 * DAY + 300, OLD, tx_fills=1)]
    new = [_start(T0, False), _fill(T0 + 60, "txflow"), _fill(T0 + 60.5, "hedge"),
           _led(T0 + 300, OLD, tx_fills=1, hl_fills=1, tx_volume=1000.0)]
    last = R.analyse(old + new)
    assert last["tx_fills"] == last["ledger"]["tx_fills"] == 1 and not last["unmarked"]
    every = R.analyse(old + new, all_runs=True)
    assert every["runs"] == every["runs_total"] == 2 and every["unmarked"]
    assert every["tx_fills"] == 2 and every["ledger"]["tx_fills"] == 2


def test_all_runs_view_adds_runs_up_but_pairs_and_dedups_within_each_run(tmp_path):
    """--all: fills and the summed ledger cover the same two runs; hours are each run's own span, not the nine days
    between them; a dust fill at the end of run A is not 'hedged' by run B's fill; the same (leg, sym, hour)
    in two runs is two accounts' money."""
    ta, tb = T0 - 9 * DAY, T0
    run_a = [_start(ta, False, ta), _fill(ta + 60, "txflow"), _fill(ta + 60.5, "hedge"),
             _fund(ta + 3600, 0.01, 1), _fill(ta + 4000, "txflow", sz=0.00004),
             _led(ta + 4100, OLD - 7 * DAY, tx_fills=2, tx_volume=1004.0, hl_fills=1, funding_tx=0.01, hours=1.0,
                  avg_oi_usd=100.0, cost_usd=0.5)]
    run_b = [_start(tb, False, tb), _fill(tb + 60, "txflow", px=90000.0), _fill(tb + 60.5, "hedge", px=90000.0),
             _fund(tb + 3600, 0.009, 1),
             _led(tb + 3700, OLD, tx_fills=1, tx_volume=900.0, hl_fills=1, funding_tx=0.009, hours=3.0,
                  avg_oi_usd=200.0, cost_usd=0.25)]
    _write(tmp_path, {"dn-a.jsonl": run_a, "dn-b.jsonl": run_b})
    a = R.analyse(R.load(tmp_path), all_runs=True)
    L = a["ledger"]
    assert a["tx_fills"] == L["tx_fills"] == 3
    assert a["tx_volume"] == pytest.approx(L["tx_volume"])
    assert a["funding_usd"] == pytest.approx(L["funding_tx"] + L["funding_hl"]) == pytest.approx(0.019)
    assert a["hedge_delay_max_s"] == pytest.approx(0.5)
    assert a["hours"] == pytest.approx((4100 + 3700) / 3600)
    assert L["cost_usd"] == pytest.approx(0.75) and L["avg_oi_usd"] == pytest.approx(175.0)   # hours-weighted
    assert a["last_ledger"]["epoch"] == OLD                         # the newest is run B's


def test_a_run_over_monday_sums_both_weeks_and_shows_the_newest_as_last(tmp_path, capsys):
    """The live runs cross Monday 14 Dec: the run's ledger rows are the old week's `epoch` record plus the new
    week's newest `ledger`, so they span what the journal rows span; last_ledger is the current week's."""
    recs = [_start(T0, False), _fill(T0 + 60, "txflow"), _fill(T0 + 61, "hedge"),
            _led(T0 + 300, OLD, tx_fills=1, tx_volume=1000.0, hl_fills=1, cost_usd=0.1, hours=0.1),
            _led(MON + 0.5, OLD, kind="epoch", tx_fills=1, tx_volume=1000.0, hl_fills=1, cost_usd=0.2, hours=48.0),
            _fill(MON + 600, "txflow"), _fill(MON + 601, "hedge"),
            _led(MON + 900, MON, tx_fills=1, tx_volume=1000.0, hl_fills=1, cost_usd=0.05, hours=0.25),
            # a record of the old week journalled after the new week's (clock-3's step back): must not win
            _led(MON + 950, OLD, kind="epoch", tx_fills=1, tx_volume=1000.0, hl_fills=1, cost_usd=0.2, hours=48.0)]
    _write(tmp_path, {"dn-20261212.jsonl": recs})
    a = R.analyse(R.load(tmp_path))
    assert a["last_ledger"]["epoch"] == MON and a["last_ledger"]["cost_usd"] == 0.05
    assert [w["epoch"] for w in a["ledger_weeks"]] == [OLD, MON]
    assert a["tx_fills"] == a["ledger"]["tx_fills"] == 2
    assert a["ledger"]["cost_usd"] == pytest.approx(0.25)
    assert R.report_cli(str(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "started fresh 2026-12-12 00:00 UTC" in out
    assert "2 weeks added up" in out and "| Week from |" in out


def test_report_cli_header_and_all_flag(tmp_path, capsys):
    ta = T0 - 3 * DAY
    _write(tmp_path, {"dn-1.jsonl": [_start(ta, False, ta), _fill(ta + 60, "txflow"), _led(ta + 300, OLD)],
                      "dn-2.jsonl": [_start(T0, False), _fill(T0 + 60, "txflow"), _led(T0 + 300, OLD)]})
    assert dn.main(["report", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "started fresh 2026-12-12 00:00 UTC" in out and "the folder holds earlier runs too, --all adds them up" in out
    assert "| tx_fills | 1 |" in out and "| legging_cost (ledger) |" in out
    assert dn.main(["report", str(tmp_path), "--all"]) == 0
    out = capsys.readouterr().out
    assert "every run in the folder, added up (2 with a fresh-start record;" in out and "| tx_fills | 2 |" in out


def test_empty_and_ledgerless_inputs():
    a = R.analyse([])
    assert a["last_ledger"] == {} and a["ledger"] == {} and a["hours"] == 0.0 and a["tx_fills"] == 0
    a = R.analyse([_start(T0, False), _fill(T0 + 60, "txflow")])
    assert a["last_ledger"] == {} and a["ledger"] == {} and a["hedge_delay_max_s"] is None
