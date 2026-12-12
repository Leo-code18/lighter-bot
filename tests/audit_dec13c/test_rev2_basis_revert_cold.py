"""rev2 (13 Dec, review of 4ac595b), angle e: entry.basis_exit_on_revert right after a start with a cold basis average.

The revert exit in PairController._plan leaves a held market (past the min hold) once p.dir x basis.dev(s) >= 0. It
does not ask whether the average is warm. On a cold start the first observation sets ema = last, so dev is exactly 0
and 0 >= 0 holds: every held market past its min hold is exited at the first plan after the books arrive, "basis back
at its mean" with no mean yet. 4ac595b (sim-2) restores the average only after a stop shorter than entry.basis_warm_s
(300 s); a longer stop (a Windows restart, a crash at night, testnet/live restarts with positions read from the venues)
still starts cold. Pre-existing, older than tonight; the option is off in every running config.

Paper exchanges and a fake clock only."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step                   # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402

H = 3600.0


async def test_rev2_a_cold_basis_average_does_not_fire_the_revert_exit_at_the_restart(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, entry={"basis_k": 1.0, "basis_exit_on_revert": True})
    cfg["dn"]["entry"]["basis_warm_s"] = 300.0
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    for ex, u in ((tx, 0.003), (hl, -0.003)):
        ex.restore({"capital": ex.capital, "pos": {"BTC": {"size": u, "avg_px": 80000.0, "n_fills": 1}}})
    ctl.plans["BTC"] = MarketPlan(1, 240.0, 0.003, clock() - 10 * H)    # held for 10 h, past any min hold
    ctl.last_rebalance = clock()                                         # sized as wanted: no resize re-dates it
    ctl.save_state()
    d = json.loads((Path(cfg["_root"]) / "state" / "dn.json").read_text(encoding="utf-8"))
    assert d["plans"]["BTC"]["dir"] == 1
    clock.advance(600.0)                                                 # down 10 minutes: the average starts cold
    again, txf, hlf, tx2, hl2 = build_pair(tmp_path, clock, cfg)
    for ex, u in ((tx2, 0.003), (hl2, -0.003)):
        ex.restore({"capital": ex.capital, "pos": {"BTC": {"size": u, "avg_px": 80000.0, "n_fills": 1}}})
    again.sync_plans_to_positions()
    assert again.plans["BTC"].dir == 1 and not again.basis.warm("BTC")
    await step(again, clock, txf, hlf, s=0.5, n=4)                       # the first two seconds with books
    assert again.plans["BTC"].dir == 1, (
        f"the first plan after a cold start exited BTC: {again.why.get('BTC')} (dev {again.basis.dev('BTC')}, "
        f"warm {again.basis.warm('BTC')}): a cold average reads dev = 0, which the revert rule takes as 'back at its mean'")
