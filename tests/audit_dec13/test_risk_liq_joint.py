"""13 Dec audit, angle "risk": the liquidation distance the deleverage guard and the entry floor use is a
per-market number (venue rule: "how far THIS market's price must move, all else fixed"). The accounts are cross
margined, so when a leg holds two markets on the SAME side (the SOL+XRP run: both short on the primary; the stock
run at 01:38 on 13 Dec: GOOGL and NVDA both long on the primary, "liq 64.8/72.5%" and "63.8/71.4%") a move of both
markets together reaches the account's maintenance margin at about HALF the distance each market reads.

The guard's rule (delta_neutral.py, module docstring and _delever_guard): "either leg's liquidation distance under
T = move_k x the realised 1 h move: trim BOTH legs". T is a price MOVE. With two correlated markets the leg can be
liquidated by a move smaller than T in both while each market's own distance still reads above T: no trim.

Source of the formula: dn_app.DnPaperExchange's docstring ("the venue's cross-margin rule: (equity - sum mmr_i x
notional_i) / notional"); LighterExchange.liq_distance_pct uses the venue's own liquidation price per position, the
same per-market quantity. The repo documents no rule for a joint move; the joint figure below is computed with the
paper exchange's own equity and maintenance (equity under sum mmr_i x notional_i = liquidated).

Paper exchanges and a fake clock only: nothing is started, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                   # noqa: E402

H = 3600.0
MMR = 0.012          # build_pair's primary paper exchange (the core PaperExchange, one mmr for every market)


def _hold_two_long(ctl, txf, hlf, tx, hl, joint_pct: float):
    """Primary: long BTC and long ETH, about $1,600 each; hedge: short the same. The primary's collateral is set so
    that a move of `joint_pct` % in BOTH markets against it brings its equity down to its maintenance margin."""
    u = {"BTC": 0.02, "ETH": 0.667}
    mid_tx = {s: txf.books[s].mid for s in u}
    mid_hl = {s: hlf.books[s].mid for s in u}
    gross = sum(u[s] * mid_tx[s] for s in u)
    cap = MMR * gross + joint_pct / 100.0 * gross            # equity - maintenance = joint_pct x gross
    tx.restore({"capital": cap, "pos": {s: {"size": u[s], "avg_px": mid_tx[s], "n_fills": 1} for s in u}})
    hl.restore({"capital": hl.capital, "pos": {s: {"size": -u[s], "avg_px": mid_hl[s], "n_fills": 1} for s in u}})
    for s in ctl.markets:                                     # plans that want what is held: nothing else trades
        q = u.get(s, 0.0)
        ctl.plans[s] = MarketPlan(1 if q else 0, q * mid_tx.get(s, 0.0), q, ctl.clock() - 10 * H)
    ctl._plan = lambda now: None
    return u, mid_tx, gross


def _joint_move_liquidates(tx, txf, u, mid_tx, move_pct: float) -> bool:
    """Move both primary books down by move_pct %, read the paper account, put the books back."""
    from dn_fixtures import TX_PX
    for s in u:
        tick = 10.0 ** -txf.specs[s].price_dec
        bid = round(mid_tx[s] * (1 - move_pct / 100.0), txf.specs[s].price_dec)
        txf.set(s, bid, bid + tick)
    eq = tx.equity()
    mm = sum(MMR * abs(tx.pos_units(s)) * txf.books[s].mid for s in u)
    for s in u:
        txf.set(s, *TX_PX[s])
    return eq <= mm


def test_risk_a_joint_move_under_T_liquidates_a_leg_whose_markets_each_read_above_T(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    u, mid_tx, gross = _hold_two_long(ctl, txf, hlf, tx, hl, joint_pct=2.0)
    T = ctl.threshold_pct("BTC")
    assert T == pytest.approx(3.0)                                    # cold: 3 x the default 1 % move
    per_market = {s: tx.liq_distance_pct(s) for s in u}
    # each market alone reads about 4 %: above T, so the guard sees nothing to do
    assert all(d > T for d in per_market.values()), per_market
    # yet a move of 2.5 % (< T) in both markets together takes the primary's equity under its maintenance margin
    assert _joint_move_liquidates(tx, txf, u, mid_tx, 2.5)
    ctl._delever_guard(clock())
    assert ctl.delever is not None, (
        f"the primary leg is liquidated by a {2.5:.1f}% move of BTC and ETH together (T {T:.1f}%), but each market's "
        f"own distance reads {per_market['BTC']:.2f}% / {per_market['ETH']:.2f}% (> T): no deleverage started")


def test_risk_the_entry_floor_lets_a_second_same_side_market_in_under_the_joint_floor(tmp_path):
    """The same root cause at the entry gate: entry_blockers projects the distance of the market being entered alone
    (proj_liq_pct: notional of THAT market), so with BTC already long on the primary, a long ETH entry is allowed
    although a joint move of less than the entry floor (T x entry_headroom) would then liquidate the leg."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    mid = txf.books["BTC"].mid
    u_btc = 0.02                                                       # $1,600 long BTC
    # collateral such that after a $1,600 ETH entry the leg is 3 % (joint) from its maintenance margin
    gross_after = 2 * u_btc * mid
    cap = MMR * gross_after + 0.03 * gross_after
    tx.restore({"capital": cap, "pos": {"BTC": {"size": u_btc, "avg_px": mid, "n_fills": 1}}})
    # (a hedge account large enough that its own leverage does not block: only the primary's margin is in question;
    # "basis-cold" is the test world's basis tracker, which has seen no prices)
    hl.restore({"capital": 3000.0, "pos": {"BTC": {"size": -u_btc, "avg_px": hlf.books["BTC"].mid,
                                                   "n_fills": 1}}})
    floor = ctl.threshold_pct("ETH") * cfg["dn"]["deleverage"]["entry_headroom"]          # 4.5 %
    eth_units = round(u_btc * mid / txf.books["ETH"].mid, 3)
    proj = ctl.proj_liq_pct(ctl.tx, "ETH", eth_units * txf.books["ETH"].mid)
    joint = (tx.equity() - MMR * gross_after) / gross_after * 100.0
    assert joint < floor                                               # 3 % < 4.5 %: under the entry floor
    b = ctl.entry_blockers("ETH", eth_units)
    assert "liq-headroom" in b, (
        f"an ETH long of {eth_units} next to a BTC long leaves the primary {joint:.2f}% from liquidation on a joint "
        f"move (entry floor {floor:.2f}%), but the entry projection reads {proj:.2f}% for ETH alone: blockers {b}")
