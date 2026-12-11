"""tools/dn_matrix.py after paper.resume: a restart that resumes the run carries the ledger on, so it is not a new
segment (12 Dec audit 2: every resumed restart added the whole week again)."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("dn_matrix", ROOT / "tools" / "dn_matrix.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _journal(tmp_path, recs):
    f = tmp_path / "dn-20261211.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    return tmp_path


def _ledger(t, vol):
    return {"t": t, "kind": "ledger", "epoch": 1000.0, "tx_volume": vol, "hl_volume": vol, "hours": t / 3600}


def test_a_resumed_restart_is_the_same_segment(tmp_path):
    m = _load()
    recs = [{"t": 1.0, "kind": "start", "resumed": False}, _ledger(100.0, 500.0),
            {"t": 200.0, "kind": "start", "resumed": True}, _ledger(300.0, 700.0),
            {"t": 400.0, "kind": "start", "resumed": True}, _ledger(500.0, 744.0)]
    st = m.run_stats(_journal(tmp_path, recs))
    assert json.dumps(st).count("1944") == 0                     # 500 + 700 + 744: the old triple count
    assert any(abs(v - 744.0) < 1e-9 for v in _numbers(st))      # the week's own volume, once


def test_a_fresh_restart_is_still_a_new_segment(tmp_path):
    m = _load()
    recs = [{"t": 1.0, "kind": "start"}, _ledger(100.0, 500.0),
            {"t": 200.0, "kind": "start"}, _ledger(300.0, 200.0),              # no `resumed` field: the old journals
            {"t": 400.0, "kind": "start", "resumed": False}, _ledger(500.0, 44.0)]
    st = m.run_stats(_journal(tmp_path, recs))
    assert any(abs(v - 744.0) < 1e-9 for v in _numbers(st))      # three runs from 0: summed


def _numbers(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from _numbers(v)
    elif isinstance(x, (list, tuple)):
        for v in x:
            yield from _numbers(v)
    elif isinstance(x, (int, float)) and not isinstance(x, bool):
        yield float(x)
