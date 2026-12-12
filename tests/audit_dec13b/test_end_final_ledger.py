"""Audit 13 Dec (b), angle "end": what is written last when a run reaches its end time (18 Dec, about 06:38 local).

dn_app.DnApp.run() breaks at the deadline and calls shutdown(): cancel_all, drain, summary.md, save_state, journal
close. The journal's `ledger` record is written only by the main tick, every 300 s, and shutdown writes none, so a
finished run's journal ends with a ledger up to 5 minutes older than the run's own final ledger (which is in the state
file and summary.md only). Every reader of finished weeks reads the journal: `python -m lbot.dn report` ('(ledger)'
rows and per-week table), tools/dn_points.py (the newest week), tools/dn_weekly.py (a week with no `epoch` record:
its last `ledger` record), tools/dn_matrix.py, and the 18 Dec report task ("whole-run totals are the epoch record
plus the last ledger record"). The fills, fees, legging, funding and hours of the run's last minutes are in none of
them (on a turn by the hourly rule in the last hour, that is the exit's fills).
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from dn_fixtures import Clock, build_pair, make_cfg, tick_all      # noqa: E402
from lbot.dn_app import DnApp                                      # noqa: E402
from lbot.strategies import dn_report                              # noqa: E402

T0 = 1_797_540_000.0                                               # 17 Dec 2026 20:40 UTC, two hours before the end


def _ledgers(folder: Path) -> list[dict]:
    return [r for r in dn_report.load(folder) if r.get("kind") in ("ledger", "epoch")]


def test_end_shutdown_journals_the_final_ledger(tmp_path):
    async def go():
        clock = Clock(T0)
        cfg = make_cfg(tmp_path)
        ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
        for _ in range(9 * 60):                                    # ledger records at the first tick and +300 s
            clock.advance(1.0)
            txf.touch()
            hlf.touch()
            await tick_all(ctl)
        # the run's end time comes 240 s after the last 5-minute ledger record: DnApp.run() breaks, shutdown() runs
        app = DnApp.__new__(DnApp)
        app.cfg, app.ctl, app.mode, app.root, app.channel = cfg, ctl, "paper", tmp_path, "dn-test"
        app.journal, app.tasks, app.extra_stoppers, app.tx_feed, app.hl_feed = ctl.journal, [], [], None, None
        final = ctl.ledger.as_dict()
        await app.shutdown()
        return final

    final = asyncio.run(go())
    recs = _ledgers(tmp_path / "logs" / "dn-test")
    assert recs, "no ledger record at all"
    last = max(recs, key=lambda r: (r.get("epoch") or 0, r.get("t") or 0))    # dn_points.last_ledger / dn_report
    got = {k: last.get(k) for k in ("hours", "tx_fills", "tx_volume", "funding_tx")}
    want = {k: final.get(k) for k in ("hours", "tx_fills", "tx_volume", "funding_tx")}
    assert abs((got["hours"] or 0) - want["hours"]) < 0.001, (
        f"the journal's last ledger of the finished run trails its final ledger: journal {got}, final {want}")
