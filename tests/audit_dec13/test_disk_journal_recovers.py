"""disk-1 fix (13 Dec audit): Journal.write never raises; while it cannot write, new entries are refused
('journal-down') and the controller says so at most once a minute; the first write that works clears it, with no
`resume`. Paper exchanges, a fake clock, tmp_path: nothing is started, nothing goes on the network."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dn_fixtures import Clock, build_pair, make_cfg                 # noqa: E402
from lbot.journal import Journal                                    # noqa: E402
from test_disk_journal_full import FullDisk, disk_full              # noqa: E402


def test_journal_write_drops_counts_and_recovers(tmp_path, monkeypatch):
    j = Journal(tmp_path, prefix="j")
    j.write("a", x=1)
    assert not j.down and j.dropped == 0
    full = disk_full(j)
    monkeypatch.setattr("lbot.journal.open", lambda *a, **k: full, raising=False)
    j.write("b")                                                    # the open file fails
    j.write("c")                                                    # and so does the reopen
    assert j.down and j.dropped == 2 and "space" in (j.last_error or "")
    monkeypatch.undo()                                              # space again
    j.write("d")
    assert not j.down and j.dropped == 2
    lines = "".join(p.read_text(encoding="utf-8") for p in tmp_path.glob("j-*.jsonl"))
    assert '"kind": "a"' in lines and '"kind": "d"' in lines and '"kind": "b"' not in lines
    j.close()


async def test_journal_down_blocks_entries_logs_once_a_minute_and_clears(tmp_path, monkeypatch, caplog):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    full = disk_full(ctl.journal)
    monkeypatch.setattr("lbot.journal.open", lambda *a, **k: full, raising=False)
    ctl.journal.write("probe")
    assert ctl.journal.down and isinstance(full, FullDisk)
    assert "journal-down" in ctl.entry_blockers("BTC", 0.001)
    caplog.set_level(logging.WARNING, logger="lbot.dn")
    for _ in range(4):                                              # 4 health checks in 30 s: one error line
        clock.advance(10.0)
        ctl._update_health(clock())
    said = [r for r in caplog.records if "journal cannot write" in r.getMessage()]
    assert len(said) == 1
    clock.advance(61.0)
    ctl._update_health(clock())
    assert len([r for r in caplog.records if "journal cannot write" in r.getMessage()]) == 2
    monkeypatch.undo()                                              # the disk has room again
    ctl.journal.write("probe")
    assert not ctl.journal.down
    assert "journal-down" not in ctl.entry_blockers("BTC", 0.001)
    ctl._update_health(clock())
    assert any("journal writes again" in r.getMessage() for r in caplog.records)
    assert ctl.pair_risk.paused is None                              # nothing to `resume`
