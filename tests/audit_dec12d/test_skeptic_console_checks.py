"""Skeptic checks for the console findings (dec12d). Paper exchanges and a fake clock only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dn_fixtures import Clock, build_pair, make_cfg, step     # noqa: E402
from test_console_cmds import hold, pin                       # noqa: E402


async def test_console2_end_state_is_hedged_and_paused(tmp_path):
    """console-2: after `resume` with STOP present and STOP deleted, the pair ends HEDGED (tx +0.01 / hl -0.01) and
    paused until a second `resume`: the state a successful resume of the outage flatten leads to anyway."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01, hedge_units=0.0)
    pin(ctl, 0.01)
    ctl.urgent_flatten = True
    ctl.pair_risk.paused = "txflow unreachable 5 min"
    ctl._sync_halts()
    stop = Path(cfg["_root"]) / "STOP"
    stop.write_text("")
    await step(ctl, clock, txf, hlf)
    ctl.resume()
    stop.unlink()
    await step(ctl, clock, txf, hlf, n=20)
    t, h = tx.pos_units("BTC"), hl.pos_units("BTC")
    assert abs(t + h) < 1e-9 and t == 0.01
    assert ctl.pair_risk.paused and "STOP" in ctl.pair_risk.paused
