"""13 Dec audit, angle "disk": how the pair's state files are written (power loss, a reader holding a file).
Paper exchanges, a fake clock, tmp_path; os.fsync / os.replace are watched or made to fail. Nothing is started."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                # noqa: E402
from lbot.risk import DayStore, RiskManager                        # noqa: E402
from lbot.strategies import dn_config as dncfg                     # noqa: E402
from dn_fixtures import TX_SPECS                                   # noqa: E402


def _watch(monkeypatch):
    """Record, in order, every fsync (with the file it was called on) and every rename."""
    events = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        try:
            name = os.readlink(f"/proc/self/fd/{fd}")          # not on Windows: fall back to the fd
        except OSError:
            name = fd
        events.append(("fsync", name))
        return real_fsync(fd)

    def replace(src, dst, *a, **kw):
        events.append(("replace", str(src), str(dst)))
        return real_replace(src, dst, *a, **kw)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    return events


def test_save_state_flushes_the_new_file_to_disk_before_the_rename(tmp_path, monkeypatch):
    """save_state writes <state>.tmp with Path.write_text and renames it over the state file. Nothing forces the
    new file's DATA to disk before the rename: NTFS journals the rename (metadata) but leaves the data in the cache for
    the lazy writer, so a power cut in the seconds after a save can leave a state file of the right name that is
    empty or full of NULs. The next start's paper_resume_check cannot read it, sets the whole saved run aside
    (.prev) and opens a FRESH paper run from the opening balances: the week's paper positions, P&L, ledger and end
    time are gone (testnet/live: the pair starts PAUSED). The bot saves every 60 s and within 2 s of any fill, so a
    power cut nearly always lands close after a save. The usual fix: write, flush, os.fsync, then os.replace."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    events = _watch(monkeypatch)
    ctl.save_state()
    renames = [e for e in events if e[0] == "replace" and e[2] == str(ctl.state_path)]
    assert renames, f"save_state did not rename a temp file over {ctl.state_path}: {events}"
    first = events.index(renames[0])
    assert any(e[0] == "fsync" for e in events[:first]), (
        f"save_state renamed its temp file over the state file without an fsync of the new data first: {events}")


def test_day_file_held_for_a_moment_at_the_day_roll_pauses_the_pair(tmp_path, monkeypatch):
    """At 00:00 UTC the pair's RiskManager rolls the day and DayStore.save renames day.tmp over the day file. On
    Windows a rename fails with PermissionError (WinError 5/32) while another process has either file open without
    delete sharing: the antivirus scanning the temp file it just saw closed, the search indexer, a backup. save_state
    retries exactly this case ("Windows: a reader can hold the file for a moment", 3 tries); DayStore.save does not:
    one PermissionError returns False and RiskManager._save PAUSES the whole pair ("cannot write the day state file:
    fix the disk/permissions, then `resume`"). No new risk is taken until a human types `resume`, in paper as in live,
    for a lock that was gone 50 ms later."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    day = tmp_path / "state" / "day.json"
    rm = RiskManager(dncfg.leg_risk_params(cfg), 2000.0, TX_SPECS, tmp_path, day_store=DayStore(day), clock=clock)
    rm.tick_day(2000.0)                               # today: the file is written
    assert day.exists() and rm.paused is None
    real = os.replace
    held = {"n": 0}

    def replace(src, dst, *a, **kw):
        if str(dst) == str(day) and held["n"] == 0:   # the first rename meets a reader; the next one would pass
            held["n"] += 1
            raise PermissionError(13, "The process cannot access the file because it is being used by another "
                                      "process", str(dst))
        return real(src, dst, *a, **kw)

    monkeypatch.setattr(os, "replace", replace)
    clock.advance(86400.0)                            # the next UTC day
    rm.tick_day(2000.0)
    assert held["n"] == 1
    assert rm.paused is None, f"a momentary lock on the day file paused the pair: {rm.paused!r}"
