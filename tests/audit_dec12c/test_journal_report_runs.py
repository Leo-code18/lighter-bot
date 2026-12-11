"""Audit 12 Dec (b), area "journal": `python -m lbot.dn report <folder>` over a channel folder that holds more than
one run.

A channel's journal folder keeps every run the channel ever had (logs/dn-paper-lighter-hedge holds runs from 28 Nov,
3 Dec, 7 Dec, 8 Dec and the run that started fresh on 10 Dec 22:38 UTC, file dn-20261210.jsonl line 1,
`"resumed": false, "fresh_why": "no saved run"`). dn_report.analyse sums fills, volume and funding over ALL of them,
measures "hours" from the first record of the oldest file, and pairs a TxFlow fill with the next hedge fill even when
that one belongs to a later run; while the rows marked "(ledger)" come from the last run's ledger only. On the live
folder at 19:52 UTC 11 Dec the report said tx_fills 119, tx_volume 7693.77, funding_usd 0.2376, 315.7 h; the current
run's own records (and its ledger) say 6 fills, 744.30, 0.0340 (0.0896 - 0.0556), about 21 h.

Synthetic journals only; nothing is read from or written to D:/lighter-bot/logs."""
from __future__ import annotations

import json

from lbot.strategies import dn_report as R

DAY = 86400.0
T_A = 1796083200.0            # 1 Dec 2026 00:00 UTC: run A
T_B = T_A + 9 * DAY           # 10 Dec: run B, a fresh start ("no saved run")


def _start(t):
    return {"t": t, "kind": "start", "resumed": False, "fresh_why": "no saved run", "run_started": t,
            "mode": "paper", "markets": ["BTC"]}


def _fill(t, leg, side, px, sz, pos):
    return {"t": t, "kind": "fill", "leg": leg, "sym": "BTC", "side": side, "px": px, "sz": sz, "fee": 0.0,
            "maker": leg == "txflow", "cid": int(t * 100), "pos": pos}


def _ledger(t, tx_fills, tx_volume, hl_fills, hl_volume, funding_tx, funding_hl, hours):
    return {"t": t, "kind": "ledger", "epoch": T_A, "tx_volume": tx_volume, "tx_fills": tx_fills,
            "hl_volume": hl_volume, "hl_fills": hl_fills, "tx_fees": 0.0, "hl_fees": 0.0,
            "funding_tx": funding_tx, "funding_hl": funding_hl, "legging_cost": 0.0, "cost_usd": 0.0,
            "hours": hours, "start_equity": 500.0, "pnl_usd": 0.0}


def _write(folder):
    run_a = [
        _start(T_A),
        _fill(T_A + 60, "txflow", "sell", 100000.0, 0.01, -0.01),
        _fill(T_A + 60.5, "hedge", "buy", 100000.0, 0.01, 0.01),
        {"t": T_A + 3600, "kind": "funding", "leg": "txflow", "sym": "BTC", "units": -0.01, "rate_pct_h": 0.001,
         "usd": 0.01, "estimate": False, "settled": True, "hour": int(T_A + 3600)},
        # a dust fill below the hedge venue's minimum: never hedged in run A (the run then ends)
        _fill(T_A + 4000, "txflow", "sell", 100000.0, 0.00004, -0.01004),
        _ledger(T_A + 4100, 2, 1004.0, 1, 1000.0, 0.01, 0.0, 1.14),
    ]
    run_b = [
        _start(T_B),
        _fill(T_B + 60, "txflow", "sell", 90000.0, 0.01, -0.01),
        _fill(T_B + 60.5, "hedge", "buy", 90000.0, 0.01, 0.01),
        {"t": T_B + 3600, "kind": "funding", "leg": "txflow", "sym": "BTC", "units": -0.01, "rate_pct_h": 0.001,
         "usd": 0.009, "estimate": False, "settled": True, "hour": int(T_B + 3600)},
        _ledger(T_B + 3700, 1, 900.0, 1, 900.0, 0.009, 0.0, 1.03),
    ]
    for name, recs in (("dn-20261201.jsonl", run_a), ("dn-20261210.jsonl", run_b)):
        (folder / name).write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")


def test_report_fill_and_funding_rows_describe_the_same_run_as_its_ledger_rows(tmp_path):
    """The report prints journal rows (fills, volume, funding) next to rows taken from the last ledger
    (legging_cost, cost_usd). With two runs in the folder the two halves describe different runs."""
    _write(tmp_path)
    a = R.analyse(R.load(tmp_path))
    L = a["last_ledger"]
    assert a["tx_fills"] == L["tx_fills"], f"report tx_fills {a['tx_fills']} vs the run's ledger {L['tx_fills']}"
    assert abs(a["tx_volume"] - L["tx_volume"]) < 0.01
    assert abs(a["funding_usd"] - (L["funding_tx"] + L["funding_hl"])) < 1e-6


def test_report_hedge_delay_does_not_pair_a_fill_with_the_next_runs_hedge(tmp_path):
    """Run A ends with an unhedged dust fill; the next hedge fill on BTC is run B's, nine days later. The report
    calls that a hedge delay of nine days."""
    _write(tmp_path)
    a = R.analyse(R.load(tmp_path))
    assert a["hedge_delay_max_s"] is None or a["hedge_delay_max_s"] < 3600, a["hedge_delay_max_s"]
