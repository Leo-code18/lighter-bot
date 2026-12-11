"""tools/dn_points.py reads the newest week's ledger, not a corrected record of the week before that the bot writes
a few seconds after Monday 00:00 UTC (12 Dec audit 2, clock-4; audit 3 noted the tool still had the flaw)."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("dn_points", ROOT / "tools" / "dn_points.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _write(tmp_path, recs):
    (tmp_path / "dn-20261214.jsonl").write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    return tmp_path


def test_a_corrected_record_of_the_old_week_is_not_the_current_ledger(tmp_path):
    m = _load()
    old, new = 1000.0, 1000.0 + 7 * 86400
    recs = [{"t": new - 60, "kind": "ledger", "epoch": old, "hours": 160.0, "tx_volume": 5000.0},
            {"t": new + 1, "kind": "epoch", "epoch": old, "hours": 167.0, "tx_volume": 5100.0},
            {"t": new + 2, "kind": "ledger", "epoch": new, "hours": 0.0, "tx_volume": 0.0},
            {"t": new + 5, "kind": "epoch", "epoch": old, "hours": 168.0, "tx_volume": 5200.0, "corrected": True},
            ]
    assert m.last_ledger(_write(tmp_path, recs))["epoch"] == new
    recs.append({"t": new + 300, "kind": "ledger", "epoch": new, "hours": 0.08, "tx_volume": 40.0})
    got = m.last_ledger(_write(tmp_path, recs))
    assert got["epoch"] == new and got["tx_volume"] == 40.0


def test_within_one_week_it_is_still_the_last_record(tmp_path):
    m = _load()
    recs = [{"t": 10.0, "kind": "ledger", "epoch": 1000.0, "hours": 1.0, "tx_volume": 1.0},
            {"t": 20.0, "kind": "ledger", "epoch": 1000.0, "hours": 2.0, "tx_volume": 2.0},
            {"t": 20.0, "kind": "ledger", "epoch": 1000.0, "hours": 2.0, "tx_volume": 3.0}]
    assert m.last_ledger(_write(tmp_path, recs))["tx_volume"] == 3.0
    assert m.last_ledger(tmp_path / "nothing-here") is None
