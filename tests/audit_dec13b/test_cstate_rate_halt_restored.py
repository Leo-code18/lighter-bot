"""cstate-2 (13 Dec audit b): crash-1 keeps a leg's rate-limit halt across a restart until `resume`, but nothing says
so after the restart. The restore logs only "dn state restored ... paused=None", and `ctl status` (status_line) and
`ctl risk` read the PAIR's halt (pair_risk.halted()), which a leg's rate halt is not part of: both say "halt no" /
"halted: no" while that leg's gate vetoes every entry ("N rate-limit answers in 10 min", reduce-only not allowed).
The process that took the halt logged "HALT: ..." once; a restarted one never does. An operator who restarts the bot
(or the supervisor that does) sees a healthy, idle pair that will not trade until somebody types `resume`.
Paper exchanges and a fake clock only (the rate halt itself comes from a live venue's 429s)."""
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402

HALT = "5 rate-limit answers in 10 min"


def _restart_with_a_rate_halt(tmp_path, caplog):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    ctl.tx.risk.note_rate_breach(5)                   # the leg's halt, as _send_locked takes it after 429s
    assert ctl.tx.risk.rate_halt == HALT
    ctl.save_state()                                  # crash-1: saved from the moment it is set
    path = Path(cfg["_root"]) / "state" / "dn.json"
    assert json.loads(path.read_text(encoding="utf-8"))["rate_halt"]["txflow"] == HALT
    clock.advance(120.0)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        again, *_ = build_pair(tmp_path, clock, cfg)  # the restart
    assert again.tx.risk.rate_halt == HALT and again.tx.risk.halted() is not None   # still halted: as designed
    return again


def test_a_restored_rate_halt_shows_in_ctl_status(tmp_path, caplog):
    again = _restart_with_a_rate_halt(tmp_path, caplog)
    line = again.status_line()
    assert "rate-limit" in line, f"`ctl status` after the restart: ...{line[-60:]}"


def test_a_restored_rate_halt_is_said_in_the_log_at_the_restart(tmp_path, caplog):
    _restart_with_a_rate_halt(tmp_path, caplog)
    said = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING and "rate" in r.getMessage()]
    assert said, "the restart restores a rate halt and logs nothing about it (only 'dn state restored ... paused=None')"
