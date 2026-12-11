"""Audit combo (12 Dec, second pass): no cancel/place loop. Each state of a turn, an exit, a top-up or a trim is set
up by hand, then 100 ticks run with a still market and no fills: a resting order should be placed once and left."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import Clock, build_pair, step                     # noqa: E402
from test_dn_pair_step import COARSE, one_market                    # noqa: E402
from test_dn_gap import hold                                        # noqa: E402
from lbot.markets import MarketSpec                                 # noqa: E402
from lbot.orders import Cancel, Modify, Place                       # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, MarketPlan     # noqa: E402

RH_BTC = MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0)
CORE = {**dn_fixtures.HL_SPECS, "BTC": MarketSpec("BTC", 0, 1, 4, 0.0001, 10.0)}
QUOTE = MarketSpec("BTC", 1, 1, 5, 0.00001, 40.0)                    # min_quote binds: $40

CASES = {   # name: (primary spec, hedge specs, tx units, hl units, plan units, mode)
    "coarse-offgrid-reduce": (None, COARSE, 0.0065, -0.007, 0.00625, "maker"),
    "coarse-turn-dust-above-min": (None, COARSE, 0.0005, 0.0, -0.02, "maker"),
    "coarse-turn-new-side-part": (None, COARSE, -0.0003, 0.0, 0.02, "maker"),
    "coarse-topup": (None, COARSE, 0.0063, -0.006, 0.0125, "maker"),
    "lighter-cross": (RH_BTC, CORE, 0.00015, 0.0, -0.02, "maker"),
    "lighter-exit-dust": (RH_BTC, CORE, 0.00013, -0.0001, 0.0, "maker"),
    "lighter-exit-above": (RH_BTC, CORE, 0.00023, -0.0002, 0.0, "maker"),
    "lighter-topup": (RH_BTC, CORE, 0.00437, -0.0043, 0.0125, "maker"),
    "quote-band": (QUOTE, COARSE, 0.000502, 0.0, -0.02, "maker"),
    "fine-exit-small": (None, None, 0.0001, -0.0001, 0.0, "maker"),
    "lighter-cross-taker": (RH_BTC, CORE, 0.00015, 0.0, -0.02, "taker"),
    "coarse-offgrid-reduce-makerhedge": (None, COARSE, 0.0065, -0.007, 0.00625, "makerhedge"),
    "lighter-cross-makerhedge": (RH_BTC, CORE, 0.00015, 0.0, -0.02, "makerhedge"),
}


@pytest.mark.parametrize("name", list(CASES))
async def test_no_churn(tmp_path, monkeypatch, name):
    txs, hls, tu, hu, plan, mode = CASES[name]
    if txs is not None:
        monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": txs})
    if mode == "taker":
        cfg = one_market(tmp_path, primary_env="dydx",
                         entry={"mode": "taker", "taker_slip_bps": 40.0, "taker_depth_frac": 0.5})
        cfg["risk"]["max_dev_bps"], cfg["risk"]["max_spread_bps"] = 150.0, 60.0
    elif mode == "makerhedge":
        cfg = one_market(tmp_path, hedge={"mode": "maker_first", "maker_wait_s": 20.0}, legging={"max_s": 30.0})
    else:
        cfg = one_market(tmp_path)
    clock = Clock()
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, hedge_specs=hls)
    ctl._plan = lambda now: None
    hold(tx_ex, hl_ex, "BTC", tu, hu)
    ctl.plans["BTC"] = MarketPlan((plan > 0) - (plan < 0), abs(plan) * 80000.0, plan, clock() - 1e6)
    sent = []
    real = ctl.send

    async def send(leg, ops, *a, **kw):
        sent.extend((leg.name, op) for op in ops)
        return await real(leg, ops, *a, **kw)
    ctl.send = send
    counts = []
    for i in range(300):
        if i % 20 == 0:
            ctl.fb.update(TX, "BTC", -0.001)
            ctl.fb.update(HEDGE, "BTC", 0.001)
        n = len(sent)
        await step(ctl, clock, txf, hlf)
        counts.append(sum(isinstance(op, (Place, Modify, Cancel)) for _, op in sent[n:]))
    last = sum(counts[200:])
    print(name, "ops in ticks 0-100/100-200/200-300:", sum(counts[:100]), sum(counts[100:200]), last,
          tx_ex.pos_units("BTC"), hl_ex.pos_units("BTC"), [type(op).__name__ + leg[:2] for leg, op in sent[-6:]])
    assert last <= 2, f"{last} order operations in 100 still ticks: a cancel/place loop"
