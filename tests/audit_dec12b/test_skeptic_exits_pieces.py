"""Skeptic of exits-5: does the phantom piece matter on the real tick path with taker hedges (the Lighter configs)?"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dn_fixtures import step                                         # noqa: E402
from lbot.orders import Fill                                         # noqa: E402
from test_exits_pieces import _flattened                             # noqa: E402


@pytest.mark.parametrize("hedge_mode", ["taker", "maker_first"])
async def test_skeptic_exits5_full_tick_path(tmp_path, hedge_mode):
    ctl, clock, txf, hlf, tx_ex, hl_ex = await _flattened(tmp_path)
    ctl.d["hedge"]["mode"] = hedge_mode
    ctl.resume()
    await step(ctl, clock, txf, hlf, s=50.0, n=8)
    txf.set("BTC", 80800.0, 80800.1)
    hlf.set("BTC", 80890.0, 80891.0)
    await step(ctl, clock, txf, hlf, n=4)
    n0, cost0 = ctl.ledger.forced_flattens, ctl.ledger.legging_cost
    f = Fill("BTC", True, 80800.1, 0.001, clock(), 777, maker=True, mid=80800.05)
    tx_ex.book.apply(f)
    ctl.on_fill(ctl.tx, f)
    await step(ctl, clock, txf, hlf, n=20)
    print("mode", hedge_mode, "forced", ctl.ledger.forced_flattens - n0, "legging_cost delta",
          ctl.ledger.legging_cost - cost0, "pieces", [(p.units, p.px) for p in ctl.pieces["BTC"]],
          "pos", tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC"))
    assert ctl.ledger.forced_flattens == n0
    assert abs(ctl.ledger.legging_cost - cost0) < 0.2, "legging cost booked against the phantom's old price"
