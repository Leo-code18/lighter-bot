"""Audit 13 Dec (b), angle "end": what the user's report command prints for a finished run.

docs/delta-neutral.md (section "Hours of a run") and the 11 Dec worklog give the command for a run's report as
    .venv\\Scripts\\python.exe -m lbot.dn --config config.dn-lighter-hedge.yaml report
The three week-long runs journal to logs/dn-paper-lighter-hedge, logs/dn-paper-lighter-hedge-sx and
logs/dn-paper-lighter-hedge-stocks (dn_config.channel: the config's file name). `report` is handled in lbot/dn.py
BEFORE the config is read, and its folder defaults to logs/dn-paper whatever --config says: the documented command
prints "no dn-*.jsonl journals in logs/dn-paper" (that folder does not exist on this laptop) and exits 1, or, where
an old logs/dn-paper exists, prints an unrelated run as if it were the one asked for.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from lbot import config as core          # noqa: E402
from lbot import dn                      # noqa: E402


def _journal(folder: Path, t0: float) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    recs = [{"kind": "start", "t": t0, "resumed": False, "run_started": t0, "run_deadline": t0 + 168 * 3600},
            {"kind": "fill", "t": t0 + 60, "leg": "txflow", "sym": "BTC", "side": "sell", "px": 47000.0, "sz": 0.0143,
             "fee": 0.0, "maker": True},
            {"kind": "fill", "t": t0 + 61, "leg": "hedge", "sym": "BTC", "side": "buy", "px": 47010.0, "sz": 0.0143,
             "fee": 0.0, "maker": False},
            {"kind": "hedged", "t": t0 + 61, "sym": "BTC", "after_s": 1.0},
            {"kind": "ledger", "t": t0 + 300, "epoch": 1797206400.0, "hours": 0.08, "tx_fills": 1,
             "tx_volume": 672.1, "funding_tx": 0.0, "funding_hl": 0.0, "legging_cost": 0.1, "cost_usd": 0.1,
             "avg_oi_usd": 672.0}]
    (folder / "dn-20261218.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")


def test_end_report_with_config_reads_that_configs_journal(tmp_path, monkeypatch, capsys):
    """`python -m lbot.dn --config config.dn-lighter-hedge.yaml report` (the documented command, run from the bot
    folder) must report the journal of that config's channel, logs/dn-paper-lighter-hedge."""
    shutil.copy2(ROOT / "config.dn-lighter-hedge.example.yaml", tmp_path / "config.dn-lighter-hedge.yaml")
    monkeypatch.setattr(core, "ROOT", tmp_path)               # the bot folder is tmp_path, whichever way it is found
    monkeypatch.chdir(tmp_path)                               # ... and the user runs the command from it
    _journal(tmp_path / "logs" / "dn-paper-lighter-hedge", 1797_200_000.0)
    rc = dn.main(["--config", "config.dn-lighter-hedge.yaml", "report"])
    out = capsys.readouterr().out
    assert rc == 0 and "dn-paper-lighter-hedge" in out and "tx_fills | 1" in out, (
        f"the documented report command did not read the config's journal (exit {rc}):\n{out}")
