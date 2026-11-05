"""tools/paper_runs.py: snapshot -> restore round trip in a throwaway folder (no git there, so *.example.yaml marks the
tracked configs), the order-flow capture and console copies stay out, a half-written last line is cut, a file that
looks like a key is skipped, restore never overwrites unless asked, and a manifest path cannot escape the folder."""
import gzip
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import paper_runs as pr  # noqa: E402


def make_old_laptop(root: Path) -> None:
    (root / "logs" / "dn-paper-xmr").mkdir(parents=True)
    (root / "logs" / "dn-paper-xmr" / "dn-20261027.jsonl").write_bytes(b'{"a":1}\n{"a":2}\n{"a":3, "half')
    (root / "logs" / "dn-paper-xmr" / "summary.md").write_bytes(b"# summary, no trailing newline")
    (root / "logs" / "orderflow-days").mkdir()
    (root / "logs" / "orderflow-days" / "big.jsonl").write_bytes(b"x\n" * 10)
    (root / "logs" / "console-dn-paper-xmr-err.txt").write_bytes(b"dup\n")
    (root / "logs" / "bot-dn-paper-xmr.log").write_bytes(b"line\n")
    (root / "logs" / "leaky.log").write_bytes(b"TXFLOW_AGENT_PRIVATE_KEY=0x" + b"ab" * 32 + b"\n")
    (root / "config.dn-xmr.yaml").write_text("dn: {}\n")
    (root / "config.dn-xmr.example.yaml").write_text("tracked\n")
    (root / ".env").write_text("LIGHTER_API_PRIVATE_KEY=" + "cd" * 32 + "\n")
    (root / "state").mkdir()
    (root / "state" / "day.json").write_text("{}")


def test_snapshot_selects_and_trims(tmp_path):
    make_old_laptop(tmp_path)
    assert pr.main(["--root", str(tmp_path), "snapshot"]) == 0
    man = json.loads((tmp_path / "paper-runs" / "manifest.json").read_text())
    assert set(man["files"]) == {"logs/dn-paper-xmr/dn-20261027.jsonl", "logs/dn-paper-xmr/summary.md",
                                 "logs/bot-dn-paper-xmr.log"}
    assert set(man["configs"]) == {"config.dn-xmr.yaml"}
    assert man["configs"]["config.dn-xmr.yaml"]["channel"] == "dn-paper-xmr"
    assert any("leaky.log" in s for s in man["skipped"])
    jsonl = gzip.decompress((tmp_path / "paper-runs" / "runs" / "dn-paper-xmr" / "dn-20261027.jsonl.gz").read_bytes())
    assert jsonl == b'{"a":1}\n{"a":2}\n'                                   # half-written record cut
    md = gzip.decompress((tmp_path / "paper-runs" / "runs" / "dn-paper-xmr" / "summary.md.gz").read_bytes())
    assert md == b"# summary, no trailing newline"                         # not an append-only file: kept whole
    names = {p.name for p in (tmp_path / "paper-runs").rglob("*")}
    assert ".env" not in names and "day.json" not in names and "big.jsonl.gz" not in names
    assert "dn-paper-xmr" in (tmp_path / "paper-runs" / "README.md").read_text()


def test_snapshot_is_byte_stable(tmp_path):
    make_old_laptop(tmp_path)
    pr.main(["--root", str(tmp_path), "snapshot"])
    gz = tmp_path / "paper-runs" / "runs" / "bot-dn-paper-xmr.log.gz"
    first = gz.read_bytes()
    gz.unlink()                                                            # force a rewrite of the same source
    pr.main(["--root", str(tmp_path), "snapshot"])
    assert gz.read_bytes() == first


def test_restore_round_trip_and_no_overwrite(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    make_old_laptop(old)
    pr.main(["--root", str(old), "snapshot"])
    new.mkdir()
    import shutil
    shutil.copytree(old / "paper-runs", new / "paper-runs")               # what a fresh clone carries
    (new / "logs" / "dn-paper-xmr").mkdir(parents=True)
    (new / "logs" / "dn-paper-xmr" / "summary.md").write_text("newer, keep me")
    assert pr.main(["--root", str(new), "restore"]) == 0
    assert (new / "logs" / "dn-paper-xmr" / "dn-20261027.jsonl").read_bytes() == b'{"a":1}\n{"a":2}\n'
    assert (new / "logs" / "dn-paper-xmr" / "summary.md").read_text() == "newer, keep me"
    assert (new / "config.dn-xmr.yaml").read_text() == "dn: {}\n"
    m_old = os.stat(old / "logs" / "bot-dn-paper-xmr.log").st_mtime
    assert abs(os.stat(new / "logs" / "bot-dn-paper-xmr.log").st_mtime - m_old) < 1
    assert not (new / ".env").exists()
    pr.main(["--root", str(new), "restore", "--overwrite"])
    assert (new / "logs" / "dn-paper-xmr" / "summary.md").read_bytes() == b"# summary, no trailing newline"


@pytest.mark.parametrize("bad", ["../escape.txt", "logs/../../escape.txt", "/abs/logs.txt", "state/day.json"])
def test_restore_refuses_paths_outside_logs(tmp_path, bad):
    out = tmp_path / "paper-runs"
    out.mkdir()
    (out / "x.gz").write_bytes(gzip.compress(b"x"))
    (out / "manifest.json").write_text(json.dumps({"snapshot_utc": "t", "configs": {},
                                                   "files": {bad: {"gz": "paper-runs/x.gz", "mtime": 0}}}))
    with pytest.raises(SystemExit):
        pr.main(["--root", str(tmp_path), "restore"])
    assert not (tmp_path.parent / "escape.txt").exists()
