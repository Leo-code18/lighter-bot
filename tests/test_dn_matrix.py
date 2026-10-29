"""tools/dn_matrix.py: a run the supervisor restarted is summed run by run, and --until cuts every run at one time."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import dn_matrix as dm  # noqa: E402

E = 1792972800.0                                   # one points epoch for both runs


def ledger(t, vol, hours, pnl):
    return {"t": t, "kind": "ledger", "epoch": E, "tx_volume": vol, "hours": hours, "start_equity": 500.0,
            "pnl_usd": pnl, "worst_liq_tx": 20.0, "worst_liq_hl": 15.0}


def write(folder: Path, rows):
    folder.mkdir()
    (folder / "dn-20261029.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


def test_a_restarted_run_is_summed_run_by_run_not_overwritten(tmp_path):
    """Paper 29 Oct: a 44-min sleep made four runs restart from flat. Their second ledger (same epoch, from 0) used to
    replace the first; now each run's last ledger counts, and the equity path chains the runs."""
    start = {"t": 0.0, "kind": "start", "capital_txflow": 250, "capital_hedge": 250, "leverage": {"txflow": 10}}
    write(tmp_path / "r", [start, ledger(10, 100.0, 1.0, -0.5), ledger(20, 300.0, 2.0, -1.0),
                           {**start, "t": 30.0}, ledger(40, 50.0, 1.0, +0.25), ledger(99, 80.0, 3.0, -2.0)])
    st = dm.run_stats(tmp_path / "r", until=50.0)
    assert st["segments"] == 2
    assert st["tot"]["tx_volume"] == pytest.approx(350.0) and st["tot"]["hours"] == pytest.approx(3.0)
    assert st["equity"] == pytest.approx(500.0 - 1.0 + 0.25)
    assert st["drawdown"] == pytest.approx(-1.0)
    assert st["worst"] == {"tx": 20.0, "hl": 15.0}
    one = dm.run_stats(tmp_path / "r", until=25.0)               # cut before the restart: the first run only
    assert one["segments"] == 1 and one["tot"]["tx_volume"] == pytest.approx(300.0)
    assert one["equity"] == pytest.approx(499.0)
