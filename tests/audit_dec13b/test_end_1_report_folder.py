"""end-1 (13 Dec audit 5): `python -m lbot.dn report` with no folder reads the journal of --config's channel (see
test_end_report_cmd.py). An explicit folder still wins and needs no readable config (the scheduled report passes
one); a config that cannot be read falls back to the old default, logs/dn-paper, and says so. Files only."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_end_report_cmd import _journal  # noqa: E402

from lbot import config as core          # noqa: E402
from lbot import dn                      # noqa: E402

BAD = "dn: [unclosed\n"                  # not YAML


def test_an_explicit_folder_wins_and_needs_no_readable_config(tmp_path, monkeypatch, capsys):
    (tmp_path / "config.dn-x.yaml").write_text(BAD, encoding="utf-8")
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    _journal(tmp_path / "copy", 1797_200_000.0)
    rc = dn.main(["--config", "config.dn-x.yaml", "report", str(tmp_path / "copy")])
    out = capsys.readouterr()
    assert rc == 0 and "tx_fills | 1" in out.out and "config problem" not in out.err


def test_an_unreadable_config_falls_back_to_the_old_default_and_says_so(tmp_path, monkeypatch, capsys):
    (tmp_path / "config.dn-x.yaml").write_text(BAD, encoding="utf-8")
    monkeypatch.setattr(core, "ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    _journal(tmp_path / "logs" / "dn-paper", 1797_200_000.0)
    rc = dn.main(["--config", "config.dn-x.yaml", "report"])
    out = capsys.readouterr()
    assert rc == 0 and "tx_fills | 1" in out.out
    assert "config problem" in out.err and "logs/dn-paper" in out.err
