"""Second reviewer of disk-1: how far does the maker-hedge pile-up on a full disk go when the REAL safety loop runs
(its 5-failures emergency stop included)? Paper exchanges, fake clock, tmp_path; nothing goes on the network.

Changed with the disk-1 fix (13 Dec audit): this test pinned the fault's bound (5 failed ticks, 5 untracked full-size
hedges, then the emergency stop). Journal.write no longer raises, so the loop does not fail at all on a full disk:
it now checks that the real loop runs on with ONE tracked hedge, while the journal stays unwritable (every reopen
fails too) and new entries are refused."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dn_fixtures import Clock, build_pair, make_cfg                 # noqa: E402
from test_disk_journal_full import disk_full, hold, pin              # noqa: E402


async def test_skeptic_full_disk_pile_up_is_bounded_by_the_safety_loop_stop(tmp_path, monkeypatch):
    clock = Clock()
    cfg = make_cfg(tmp_path, hedge={"mode": "maker_first"}, legging={"max_s": 60.0, "max_gap_bps": 25.0})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.006, 0.0)
    pin(ctl, 0.006)
    full = disk_full(ctl.journal)
    monkeypatch.setattr("lbot.journal.open", lambda *a, **k: full, raising=False)   # the disk stays full
    placed = []
    real_submit = hl.submit

    async def submit(approved):
        rep = await real_submit(approved)
        placed.extend(a.op for a in approved if getattr(a.op, "tag", None) == "hedge")
        return rep
    hl.submit = submit
    ticks = []

    async def tick():
        ticks.append(await ctl.safety_tick())
        if len(ticks) >= 8:
            ctl.request_stop()
        return ticks[-1]
    await ctl._loop("safety", tick, 0.01, None)                     # the real loop, 8 ticks on a full disk
    assert full.tries > 0 and ctl.journal.down and ctl.journal.dropped > 0
    assert ctl.fatal is None and not any(ticks), ticks              # no tick failed: no emergency stop needed
    sizes = [o.size for o in placed]
    assert len(placed) == 1, sizes                                  # one hedge, and the controller tracks it
    assert ctl.mhedge["BTC"] is not None
    resting = [o for o in hl.live_orders("BTC") if o.tag == "hedge" and o.status != "cancelling"]
    assert [o.cid for o in resting] == [ctl.mhedge["BTC"]]
    assert "journal-down" in ctl.entry_blockers("ETH", 0.1)         # no new risk while nothing can be recorded
