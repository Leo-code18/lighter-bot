"""13 Dec audit, angle "risk": in paper the funding a leg pays or receives is kept OUTSIDE the paper account, in
Leg.funding_paid, and added by Leg.equity() ("paper: funding booked by the ledger (live: inside exchange equity)").
DnPaperExchange.liq_distance_pct (dn_app.py) reads its own capital + P&L and never sees it. So in paper:

  * the leg's liquidation distance ignores every dollar of funding paid (or received);
  * _trim_factor mixes the two: maint = Leg.equity() - distance x notional = maintenance + funding_paid, so a leg
    that has paid funding reads a SMALLER maintenance than it has.

On the venue the funding is inside the account's equity, so its liquidation price moves with it (LighterExchange:
the venue's own liquidation_price). Paper should agree with the equity it reports. Paper exchanges and a fake clock
only: nothing is started, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import HL_SPECS, Clock, build_pair, make_cfg          # noqa: E402
from lbot.dn_app import DnPaperExchange                                # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                   # noqa: E402

H = 3600.0
MMR = 0.012


def _pair_with_dn_paper_hedge(tmp_path):
    """build_pair, with the hedge leg on the DnPaperExchange dn_app gives every paper leg of a pair."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, _ = build_pair(tmp_path, clock, cfg)
    hl = DnPaperExchange(hlf, HL_SPECS, 1000.0, 0.3, 0.3, 1.5, clock=clock, latency_taker_s=0.3, taker_fee_bps=4.5,
                         mmr_by_sym={s: MMR for s in HL_SPECS})
    hlf.on_book.append(hl.on_book)
    hlf.on_trades.append(hl.on_trades)
    ctl.hl.exchange = hl
    return clock, cfg, ctl, txf, hlf, tx, hl


def test_risk_paper_liquidation_distance_ignores_the_funding_in_the_legs_equity(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = _pair_with_dn_paper_hedge(tmp_path)
    u = 0.03                                                          # short 0.03 BTC on the hedge, ~$2,400
    m_hl, m_tx = hlf.books["BTC"].mid, txf.books["BTC"].mid
    n = u * m_hl
    cap = MMR * n + 0.05 * n                                          # 5 % from liquidation before funding
    hl.restore({"capital": cap, "pos": {"BTC": {"size": -u, "avg_px": m_hl, "n_fills": 1}}})
    tx.restore({"capital": tx.capital, "pos": {"BTC": {"size": u, "avg_px": m_tx, "n_fills": 1}}})
    for s in ctl.markets:
        q = u if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if q else 0, q * m_tx, q, clock() - 10 * H)
    ctl._plan = lambda now: None
    ctl.hl.funding_paid = -0.04 * n                                   # the hedge leg has paid $96 of funding
    eq = ctl.hl.equity()
    true_pct = (eq - MMR * n) / n * 100.0                             # 1 %: under T (3 %), under T x urgent_frac
    shown = hl.liq_distance_pct("BTC")
    ctl._delever_guard(clock())
    assert shown == pytest.approx(true_pct, abs=0.05) and ctl.delever is not None, (
        f"the hedge leg's equity is ${eq:.2f} after ${-ctl.hl.funding_paid:.2f} of funding, {true_pct:.2f}% from "
        f"liquidation (T {ctl.threshold_pct('BTC'):.1f}%), but the paper exchange reads {shown:.2f}% (funding left "
        f"out) and the deleverage guard started {'nothing' if ctl.delever is None else 'a trim'}")
