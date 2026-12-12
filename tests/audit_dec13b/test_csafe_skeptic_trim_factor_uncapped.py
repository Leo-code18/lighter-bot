"""Skeptic check for csafe-1: the over-cut comes from the paper cap at 100% only. With both held markets reading under
the cap, _trim_factor's implied maintenance is the true one (paper: sum mmr x notional) and r equals the factor that
puts each leg back at T x target_headroom. A fix must keep this case unchanged (the running SX and stocks runs read
about 64% per market, uncapped)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg     # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan      # noqa: E402


def _hold(ex, pos):
    ex.restore({"capital": ex.capital,
                "pos": {s: {"size": u, "avg_px": ex.feed.books[s].mid, "n_fills": 1} for s, u in pos.items()}})


async def test_csafe_skeptic_trim_factor_is_exact_when_no_reading_is_capped(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    sol = 2000.0 / ctl.tx.mid("SOL")                    # BTC $4000 + SOL $2000 on $1000: both readings far under 100%
    _hold(tx, {"BTC": 0.05, "SOL": sol})
    _hold(hl, {"BTC": -0.05, "SOL": -sol})
    for s in ctl.markets:
        u = {"BTC": 0.05, "SOL": sol}.get(s, 0.0)
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * (ctl.tx.mid(s) or 0.0), u, clock() - 30 * 3600)
    ctl._plan = lambda now: None
    m1 = int(ctl.clock() // 60)
    ctl.moves.restore({s: [[m, ctl.tx.mid(s) * 0.95, ctl.tx.mid(s) * 1.05] for m in range(m1 - 59, m1 + 1)]
                       for s in ("BTC", "SOL")})
    assert ctl.threshold_pct("BTC") == pytest.approx(25.0)
    assert tx.liq_distance_pct("SOL") < 99.0 and tx.liq_distance_pct("BTC") < 99.0
    tgt = 25.0 * float(cfg["dn"]["deleverage"]["target_headroom"]) / 100.0
    want = min(leg.equity() / (leg.gross(ctl.markets) * tgt + leg.exchange.mmr * leg.gross(ctl.markets))
               for leg in (ctl.tx, ctl.hl))
    r = ctl._trim_factor()
    assert r == pytest.approx(min(want, 0.95), rel=0.03), (r, want)
