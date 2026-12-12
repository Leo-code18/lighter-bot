"""13 Dec audit c, angle "live2" (second pass on the live Lighter adapter), question (a): the account socket keeps an
OLD liquidation price when Lighter reports 0 for a position that still exists.

lighter_exchange.handle_account_msg only stores a liquidation price above 0 and otherwise keeps whatever it had;
_ingest_account (the REST read) pops it. A position that closes and re-opens the other way in a small size (a turn,
a flatten and re-entry: the hedge leg closes in one IOC when the primary's exit filled in one trade) has no
liquidation price at all (a small long cannot be liquidated: Lighter reports 0), but liq_distance_pct keeps reading
the closed SHORT's price (above the mid, the wrong side for a long). The controller turns that stale distance into an
implied maintenance of almost the whole equity (eq - ld x the new small notional), so the leg's joint distance
collapses (a false deleverage of every market on both legs), the entry floor blocks the market and hedge_room_ok
refuses hedges, until the next REST read (reconcile_s, 60 s) pops it.

Offline: the fake venue of tests/audit_dec13/test_live_adapter.py; nothing signs, nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec13"))

import test_live_adapter as tla                                         # noqa: E402
from lbot.orders import Fill                                            # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                    # noqa: E402


def _pos(rows):
    """One account_all update with only positions: (market_id, signed units, liquidation_price as Lighter sends it)."""
    return {"type": "update/account_all", "positions": {
        str(mid): {"market_id": mid, "position": f"{abs(q)}", "sign": 1 if q >= 0 else -1, "liquidation_price": lp}
        for mid, q, lp in rows}}


async def _turned_hedge(tmp_path):
    """The Lighter hedge account holds BTC short 0.0067 (about $540, liquidation 45% above) and ETH short 0.0875 (about
    $210, far). BTC's short closes in one message (one IOC), then a first small long of BTC (0.0002, one minimum order)
    opens: Lighter reports liquidation price 0 for both (nothing to liquidate)."""
    clock, ctl, ex, venue = await tla._hedge_only(tmp_path)
    mb, me = ctl.hl.mid("BTC"), ctl.hl.mid("ETH")
    ex.handle_account_msg(_pos([(1, -0.0067, f"{mb * 1.45:.1f}"), (0, -0.0875, f"{me * 2.1:.2f}")]))
    assert ex.liq_distance_pct("BTC") == pytest.approx(45.0, abs=0.01)
    joint0 = ctl.leg_liq_pct(ctl.hl)
    assert joint0 is not None and joint0 > 30.0                 # a healthy leg at about 3x
    ex.handle_account_msg(_pos([(1, 0.0, "0")]))                 # BTC short closed in one trade
    ex.handle_account_msg(_pos([(1, 0.0002, "0")]))              # BTC long opened: no liquidation price
    # the primary (paper) mirrors it: ETH long 0.0875 held, BTC turned short and entering (first 0.0002 filled)
    book = ctl.tx.exchange.book
    book.apply(Fill("ETH", False, 2400.0, 0.0875, clock(), 1, fee_usd=0.0, maker=True, mid=2400.005))
    book.apply(Fill("BTC", True, 80000.0, 0.0002, clock(), 2, fee_usd=0.0, maker=True, mid=80000.05))
    ctl.plans["ETH"] = MarketPlan(1, 210.0, 0.0875, clock() - 3600.0)
    ctl.plans["BTC"] = MarketPlan(-1, 300.0, -0.00375, clock() - 60.0)
    return clock, ctl, ex, venue


async def test_live2_1_a_liquidation_price_of_0_on_the_socket_keeps_the_closed_shorts_price(tmp_path):
    """The venue says the new long has no liquidation price (0). The adapter must not keep reading the old short's,
    which lies ABOVE the mid (a long is never liquidated by a rise). The REST path already pops it on 0."""
    clock, ctl, ex, venue = await _turned_hedge(tmp_path)
    ld = ex.liq_distance_pct("BTC")
    assert ld is None, (f"a BTC long the venue reports with liquidation price 0 reads {ld:.1f}% to liquidation, from "
                        f"the closed short's price {ex.liq_price.get('BTC'):.1f} (above the mid "
                        f"{ctl.hl.mid('BTC'):.1f})")


async def test_live2_1_the_stale_price_collapses_the_legs_joint_distance_and_starts_a_false_deleverage(tmp_path):
    """What the controller does with it: the stale 45% on a $16 long implies a maintenance of $243 of the $250
    equity, the joint distance of the leg drops from about 32% to about 3%, and with T at 4.5% (a 1.5% hourly
    range) the deleverage guard trims every market of both legs. The true joint distance of this leg (configured
    maintenance 1.2% of $226) is over 100%."""
    clock, ctl, ex, venue = await _turned_hedge(tmp_path)
    joint = ctl.leg_liq_pct(ctl.hl)
    assert joint is not None and joint > 30.0, (
        f"the hedge leg's joint distance reads {joint:.2f}% after a BTC short closed and a 0.0002 BTC long opened "
        f"(it read over 30% before; nothing got riskier)")
    ctl.d["deleverage"]["default_move_pct"] = 1.5                # T = 3 x 1.5% = 4.5%
    ctl._delever_guard(clock())
    assert ctl.delever is None, f"a false deleverage started: {ctl.delever}"


async def test_live2_1_the_stale_price_blocks_the_markets_entries_and_hedges(tmp_path):
    """The same stale price in proj_liq_pct: adding $100 of BTC to the hedge leg projects under 2% to liquidation,
    under the entry floor (1.5 x T) and under hedge_room_ok's 0.6 x T: the hedge of a primary fill is refused
    ("hedge:liq-distance") and the legging guard unwinds the primary fill instead."""
    clock, ctl, ex, venue = await _turned_hedge(tmp_path)
    p = ctl.proj_liq_pct(ctl.hl, "BTC", 100.0)
    floor = ctl.threshold_pct("BTC") * ctl.d["deleverage"]["entry_headroom"]
    assert p is not None and p > floor, (f"adding $100 of BTC to a leg of $226 on $250 equity projects {p:.2f}% to "
                                         f"liquidation, under the entry floor {floor:.2f}%")
