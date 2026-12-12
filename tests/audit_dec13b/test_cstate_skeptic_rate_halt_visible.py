"""Skeptic check of cstate-2: after a restart with a restored rate halt on the TxFlow leg, the planner wants to enter
(mechanics profile: every market's carry pays). What does the operator see? The gate's veto line is logged (INFO, once a
minute per market), but its reason is cut to "halted:5", and status still says "halt no"."""
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402


def test_skeptic_restored_rate_halt_shows_only_as_a_cut_veto_reason(tmp_path, caplog):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    ctl.tx.risk.note_rate_breach(5)
    ctl.save_state()
    clock.advance(120.0)
    again, txf, hlf, tx_ex, _ = build_pair(tmp_path, clock, cfg)
    assert again.tx.risk.rate_halt

    async def go():
        for _ in range(20):
            clock.advance(1.0)
            txf.touch()
            hlf.touch()
            await again.safety_tick()
            await again.tick()

    with caplog.at_level(logging.INFO):
        asyncio.run(go())
    vetoes = [r.getMessage() for r in caplog.records if r.getMessage().startswith("veto txflow")]
    assert vetoes, "no entry was tried in 20 s"
    assert all("halted:5" in v for v in vetoes), vetoes
    assert not any("rate" in v for v in vetoes)          # the reason is cut to its first word
    assert all(tx_ex.pos_units(s) == 0 for s in ("BTC", "ETH", "SOL"))   # nothing opened: fails safe
    assert "halt no" in again.status_line()
    assert any(k.startswith("halted:") for k in again.tx.risk.vetoes)  # `ctl risk` shows the count, cut the same way
