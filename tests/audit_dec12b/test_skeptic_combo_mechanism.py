"""Skeptic check (12 Dec, second pass): which cancel removes the sub-minimum exit remainder of combo-2, and what is
left on both legs afterwards. Passes on HEAD: it documents the mechanism, it does not assert a fault."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import Clock, build_pair, buy_through              # noqa: E402
from test_dn_pair_step import one_market                            # noqa: E402
from test_dn_gap import hold                                        # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                # noqa: E402
from test_combo_exit_dust import CORE, RH_BTC, resting, ticks      # noqa: E402


@pytest.mark.xfail(strict=False, reason="combo-2 fixed: this test records the pre-fix mechanism (the reprice cancel "
                                       "that stranded the remainder), which the fix removes on purpose")
async def test_skeptic_combo_2_the_reprice_cancel_strands_the_remainder(tmp_path, monkeypatch):
    monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": RH_BTC})
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=CORE)
    ctl._plan = lambda now: None
    seen = []
    orig = ctl.journal.write
    ctl.journal.write = lambda ev, **kw: (seen.append((ev, kw)), orig(ev, **kw))[1]
    hold(tx_ex, hl_ex, "BTC", 0.002)
    ctl.plans["BTC"] = MarketPlan(0, 0.0, 0.0, clock() - 1e6)
    o = None
    for _ in range(40):
        await ticks(ctl, clock, txf, hlf, 1)
        o = resting(ctl, tx_ex)
        if o is not None:
            break
    buy_through(txf, "BTC", o.price + 1.0, size=0.00187)
    await ticks(ctl, clock, txf, hlf, 4)
    assert resting(ctl, tx_ex) is not None
    txf.set("BTC", 79990.0, 79990.1)
    hlf.set("BTC", 80080.0, 80081.0)
    await ticks(ctl, clock, txf, hlf, 60)
    whys = [kw.get("why") for ev, kw in seen if ev == "cancel"]
    print("cancels:", whys)
    print("tx", tx_ex.pos_units("BTC"), "hl", hl_ex.pos_units("BTC"), "resting", resting(ctl, tx_ex))
    assert any(w and "modify could fill twice" in w for w in whys)
    assert tx_ex.pos_units("BTC") == pytest.approx(0.00013)
    assert resting(ctl, tx_ex) is None
