"""Audit dec12b, area "exits": self.pieces (primary fills awaiting their hedge) against the true net after a flatten."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_pair_step)

from dn_fixtures import Clock, build_pair, step                     # noqa: E402
from test_dn_pair_step import one_market                             # noqa: E402
from lbot.orders import Fill                                        # noqa: E402


def held(tx_ex, hl_ex, clock, tx_units, hl_units):
    t = clock()
    if tx_units:
        tx_ex.book.apply(Fill("BTC", tx_units < 0, 80000.0, abs(tx_units), t, 901))
    if hl_units:
        hl_ex.book.apply(Fill("BTC", hl_units < 0, 80090.0, abs(hl_units), t, 902))


async def _flattened(tmp_path):
    """An outage flatten: the primary venue is down past outage.flatten_after_min, the hedge leg is closed; the primary
    comes back and its naked leg is closed too (the documented sequence). Then `resume`."""
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg)
    ctl._plan = lambda now: None
    held(tx_ex, hl_ex, clock, 0.01, -0.01)                    # a hedged pair: nothing awaits a hedge
    txf.connected = False
    ctl.tx.down_since = clock() - cfg["dn"]["outage"]["flatten_after_min"] * 60.0 - 1.0
    for _ in range(30):
        await step(ctl, clock, txf, hlf)
    assert ctl.urgent_flatten and hl_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12), "setup: hedge leg closed"
    txf.connected = True
    for _ in range(40):
        await step(ctl, clock, txf, hlf)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.0, abs=1e-12), "setup: the returned primary leg closed"
    assert abs(hl_ex.pos_units("BTC")) < 1e-4, "setup: both legs flat"
    return ctl, clock, txf, hlf, tx_ex, hl_ex


async def test_exits5_a_flatten_leaves_a_phantom_unhedged_piece(tmp_path):
    """The hedge leg is closed first (no primary piece to cover: the pair was hedged), then the primary's closing
    sell lands in self.pieces as an "unhedged" fill that nothing will ever hedge (the hedge leg is already flat).
    pieces are never pruned, so the pair is flat while the pieces say 0.01 BTC short is waiting for its hedge."""
    ctl, *_ = await _flattened(tmp_path)
    left = sum(p.units for p in ctl.pieces["BTC"])
    assert left == pytest.approx(0.0, abs=1e-9), f"pieces hold {left:+.5f} BTC unhedged while both legs are flat"


async def test_exits5_the_phantom_piece_makes_the_legging_guard_cut_a_fresh_net_at_once(tmp_path):
    """After the flatten and `resume`, the price is 1% higher. A new primary SELL of 0.001 BTC fills at the new price
    and is not hedged yet. The legging guard's reference (unhedged_vwap of the short pieces) averages in the phantom
    0.01 short at the old price, so it reads ~90 bps adverse at once and force-flattens on its second look, 0.5 s
    after the fill, with the price unchanged since the fill."""
    ctl, clock, txf, hlf, tx_ex, hl_ex = await _flattened(tmp_path)
    ctl.resume()
    await step(ctl, clock, txf, hlf, s=50.0, n=8)              # past legging.cooldown_s of anything before
    assert clock() >= ctl.cooldown_until
    txf.set("BTC", 80800.0, 80800.1)
    hlf.set("BTC", 80890.0, 80891.0)
    f = Fill("BTC", True, 80800.1, 0.001, clock(), 777, maker=True, mid=80800.05)
    tx_ex.book.apply(f)
    ctl.on_fill(ctl.tx, f)
    n0 = ctl.ledger.forced_flattens
    sent = []
    real = ctl.send

    async def spy(leg, ops, *a, **kw):
        sent.extend((leg.name, op) for op in ops)
        return await real(leg, ops, *a, **kw)
    ctl.send = spy
    await ctl._legging_guard("BTC", clock())                   # first look: the naked clock starts
    clock.advance(0.5)
    txf.touch()
    hlf.touch()
    await ctl._legging_guard("BTC", clock())                   # 0.5 s later, nothing moved
    cuts = [op for _, op in sent if getattr(op, "tag", None) == "unwind"]
    assert ctl.ledger.forced_flattens == n0 and not cuts, (
        f"legging flatten after 0.5 s with no price move: reference {ctl.naked_ref['BTC']:.1f} vs the fill at 80800.1")
