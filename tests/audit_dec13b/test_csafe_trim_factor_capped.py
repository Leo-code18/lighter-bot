"""13 Dec audit b, angle csafe: _trim_factor (c9979b1, risk-1) now solves each held market's cut against the LEG's gross
(max(gross, n)), but still takes that market's maintenance from its own distance, maint = eq - ld x n_sym, with no
"far reading tells nothing" filter. The paper exchanges (lbot/paper.py:339 and lbot/dn_app.py:85) cap the distance at
100%: a small market on a well-collateralised leg (true distance several hundred %) reads 100%, so the implied
maintenance is eq - n_small, nearly the whole equity. Before c9979b1 that market's term was eq / (n_small x T' + eq -
n_small) >= 1 and changed nothing; now it is eq / (gross x T' + eq - n_small), far under the true factor, and it wins
the min: every market of BOTH legs is cut much deeper than the breach needs. leg_liq_pct (the joint figure) already
drops readings of 50% or more for exactly this reason; _trim_factor does not.

Real sequence: SOL+XRP or GOOGL+NVDA paper run, one market held small (a slice-built entry, an exit or a turn under
way, or the carry weights favour the other market), and a fast hour lifts T over the leg's distance. The guard then
cuts the pair to ~x0.46 where x0.75 restores T x target_headroom: about 30% of the pair's notional more is traded
(maker or taker fees, plus the carry of the cut part) for no risk reason.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step     # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan            # noqa: E402


def _hold(ex, pos):
    ex.restore({"capital": ex.capital,
                "pos": {s: {"size": u, "avg_px": ex.feed.books[s].mid, "n_fills": 1} for s, u in pos.items()}})


def _fast_hour(ctl, syms):
    """60 minutes of 1 h range of ~9.5% for each market: T = min(3 x 9.5, 25) = 25% (max_pct)."""
    m1 = int(ctl.clock() // 60)
    bars = {}
    for s in syms:
        mid = ctl.tx.mid(s)
        bars[s] = [[m, mid * 0.95, mid * 1.05] for m in range(m1 - 59, m1 + 1)]
    ctl.moves.restore(bars)


async def test_csafe_trim_factor_overcuts_when_a_small_market_reads_the_capped_100pct(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    # BTC large, SOL small (a market being built or closed): tx 4000 + 100 USD on 1000 USD of collateral, hedged
    _hold(tx, {"BTC": 0.05, "SOL": 1.0})
    _hold(hl, {"BTC": -0.05, "SOL": -1.0})
    for s in ctl.markets:
        u = {"BTC": 0.05, "SOL": 1.0}.get(s, 0.0)
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * (ctl.tx.mid(s) or 0.0), u, clock() - 30 * 3600)
    ctl._plan = lambda now: None
    _fast_hour(ctl, ["BTC", "SOL"])
    assert ctl.threshold_pct("BTC") == pytest.approx(25.0)
    # the readings: BTC ~23.8% (a real breach of T = 25%), SOL capped at 100% (true ~950%)
    assert tx.liq_distance_pct("BTC") < 25.0
    assert tx.liq_distance_pct("SOL") == pytest.approx(100.0)

    # the factor that puts each leg back at T x target_headroom with its TRUE maintenance (paper: mmr x gross):
    # eq / (gross x T' + mmr x gross), the formula _trim_factor's docstring states
    tgt = 25.0 * float(cfg["dn"]["deleverage"]["target_headroom"]) / 100.0
    want = min(leg.equity() / (leg.gross(ctl.markets) * tgt + leg.exchange.mmr * leg.gross(ctl.markets))
               for leg in (ctl.tx, ctl.hl))
    assert 0.7 < want < 0.8
    r = ctl._trim_factor()
    assert r >= want * 0.97, (
        f"trim factor x{r:.3f} where x{want:.3f} restores T x target_headroom on both legs: SOL's capped 100% "
        f"reading implies a maintenance of eq - n_SOL (~$900 of $1000), and since c9979b1 that is solved against "
        f"the whole leg gross, so the pair is cut {100 * (1 - r):.0f}% instead of {100 * (1 - want):.0f}%")


async def test_csafe_delever_guard_trims_the_plan_deeper_than_needed(tmp_path):
    """The same through the guard itself: the BTC plan after the trim."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    _hold(tx, {"BTC": 0.05, "SOL": 1.0})
    _hold(hl, {"BTC": -0.05, "SOL": -1.0})
    for s in ctl.markets:
        u = {"BTC": 0.05, "SOL": 1.0}.get(s, 0.0)
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * (ctl.tx.mid(s) or 0.0), u, clock() - 30 * 3600)
    ctl._plan = lambda now: None
    _fast_hour(ctl, ["BTC", "SOL"])
    ctl._delever_guard(clock())
    assert ctl.delever is not None, "BTC at ~23.8% < T 25%: a trim is due"
    kept = abs(ctl.plans["BTC"].units) / 0.05
    assert kept >= 0.70, (f"the BTC plan was cut to x{kept:.2f} of the position (x~0.75 restores the target "
                          f"headroom on both legs): over-trim from SOL's capped 100% distance")
