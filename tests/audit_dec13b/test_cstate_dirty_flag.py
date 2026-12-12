"""cstate-1 (13 Dec audit b): save_state() clears the dirty flag (and stamps _paper_saved) BEFORE atomic_write. When the
write then fails (a reader such as the antivirus holds the state file through all 3 rename tries: Windows answers
PermissionError, a sharing violation), the fill that made the state dirty is not saved again 2 s later, as crash-3
promises ("at most 2 s can be lost, in every mode"): outside paper.resume the next save is the 5-minute ledger write
(paper.resume: the 60 s save). A crash in that window loses the fill's ledger counts (volume, fees, funding) and, in
paper.resume, the fill itself. Paper exchanges, a fake clock, the real atomic_write with os.replace refused."""
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402


def test_a_failed_save_after_a_fill_is_retried_within_seconds(tmp_path, monkeypatch):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, cfg)
    assert not ctl.paper_resume                       # the testnet/live save cadence: dirty + 2 s, else 5 minutes
    ctl.pair_risk.paused = "audit: nothing trades"     # no order, no fill of its own: only the one below
    path = Path(cfg["_root"]) / "state" / "dn.json"

    async def go():
        for _ in range(3):                            # the first ticks: the 5-minute ledger record and a save
            clock.advance(1.0)
            txf.touch()
            hlf.touch()
            await ctl.safety_tick()
            await ctl.tick()
        assert json.loads(path.read_text(encoding="utf-8"))["ledger"]["tx_fills"] == 0

        # a fill is booked (what on_fill does to the state): the ledger moves and the state is dirty
        ctl.ledger.tx_fills = 7
        ctl._paper_dirty = True

        refused = {"n": 0}
        real_replace = os.replace

        def replace(src, dst, *a, **k):
            if str(dst).endswith("dn.json") and refused["n"] < 3:
                refused["n"] += 1                     # the antivirus holds dn.json through the 3 tries
                raise PermissionError(13, "The process cannot access the file because it is being used")
            return real_replace(src, dst, *a, **k)

        monkeypatch.setattr(os, "replace", replace)
        clock.advance(2.5)
        txf.touch()
        hlf.touch()
        await ctl.safety_tick()
        await ctl.tick()                              # the save after the fill: refused 3 times
        assert refused["n"] == 3
        for _ in range(30):                           # the reader lets go; 30 s pass (well under 5 minutes)
            clock.advance(1.0)
            txf.touch()
            hlf.touch()
            await ctl.safety_tick()
            await ctl.tick()

    asyncio.run(go())
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["ledger"]["tx_fills"] == 7, "the fill is still not on disk 30 s after the failed save"
