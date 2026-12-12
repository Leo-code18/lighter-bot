"""end-2 (13 Dec audit 5): the final `ledger` record of a shutdown is written in its own try. A journal that raises
on it never skips the summary or save_state. Paper legs and a fake clock only."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from dn_fixtures import Clock, build_pair, make_cfg, tick_all      # noqa: E402
from lbot.dn_app import DnApp                                      # noqa: E402


def test_a_journal_that_raises_on_the_final_ledger_never_skips_save_state(tmp_path):
    async def go():
        clock = Clock(1_797_540_000.0)
        cfg = make_cfg(tmp_path)
        ctl, txf, hlf, *_ = build_pair(tmp_path, clock, cfg)
        for _ in range(5):
            clock.advance(1.0)
            txf.touch()
            hlf.touch()
            await tick_all(ctl)
        orig = ctl.journal.write

        def write(kind, **kw):
            if kind == "ledger":
                raise OSError("disk full")
            return orig(kind, **kw)
        ctl.journal.write = write
        ctl.plans["BTC"].dir = -1                       # changed after the last save: only shutdown's save keeps it
        app = DnApp.__new__(DnApp)
        app.cfg, app.ctl, app.mode, app.root, app.channel = cfg, ctl, "paper", tmp_path, "dn-test"
        app.journal, app.tasks, app.extra_stoppers, app.tx_feed, app.hl_feed = ctl.journal, [], [], None, None
        await app.shutdown()

    asyncio.run(go())
    state = json.loads((tmp_path / "state" / "dn.json").read_text(encoding="utf-8"))
    assert state["plans"]["BTC"]["dir"] == -1
    assert (tmp_path / "logs" / "dn-test" / "summary.md").exists()
