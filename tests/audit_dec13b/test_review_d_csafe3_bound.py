"""Review D of fix-d (13 Dec audit 5), csafe-3: the repair bounds the wait of an urgent trim on a one-sided hedge book
by outage.flatten_after_min. These check the other side of that bound: no trim goes out early, and a hedge book that
has both sides again ends the wait (the trim then goes out the normal way, the hedge following it).

Paper exchanges and a fake clock only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step                   # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402
from test_review_d_csafe3_no_end import _one_sided                           # noqa: E402

H = 3600.0


async def test_review_d_the_one_sided_wait_holds_until_its_bound_and_a_whole_book_ends_it(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, deleverage={"min_pct": 25.0, "max_pct": 25.0, "entry_headroom": 1.25})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    tx.restore({"capital": 1000.0, "pos": {"BTC": {"size": 0.08, "avg_px": 80000.0, "n_fills": 1}}})
    hl.restore({"capital": 3000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = 0.08 if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if u else 0, u * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    _one_sided(hlf, "BTC", 80090.0)
    await step(ctl, clock, txf, hlf, n=4)
    assert ctl.delever is not None and ctl.delever["urgent"], ctl.delever
    lim = cfg["dn"]["outage"]["flatten_after_min"] * 60.0
    await step(ctl, clock, txf, hlf, s=10.0, n=int(lim / 10) - 30)      # 55 of the 60 minutes
    assert tx.pos_units("BTC") == 0.08, "the primary was trimmed before the bound while the hedge book is one-sided"
    assert "BTC" in ctl._one_sided_since
    hlf.set("BTC", 79990.0, 80010.0)                 # the asks are back: the wait ends, the trim goes the normal way
    await step(ctl, clock, txf, hlf, s=0.5, n=40)
    assert "BTC" not in ctl._one_sided_since
    assert tx.pos_units("BTC") < 0.08 - 1e-9
    assert ctl.naked_usd("BTC") <= ctl.tol("BTC"), "the hedge did not follow the trim on a whole book"
