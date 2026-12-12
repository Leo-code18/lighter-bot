"""13 Dec audit, angle "race": console commands that land while the main tick is inside an order call.

The main tick decides once, at its start, which branch _trade runs (normal / halted / flatten), then awaits one order
call per market. On a real venue each call is a network round trip (50-500 ms on Lighter), and the console task runs
in those gaps. A `kill` landing there is acknowledged ("paused: ...") while the rest of the tick goes on as decided:
the gate cannot stop it either, because `kill` sets only the pair's pause and the legs' gates learn of it at the next
tick's _sync_halts. Paper exchanges and a fake clock; the order call of the first market is held on an asyncio.Event
to stand for its round trip. Nothing is started, nothing goes on the network."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step     # noqa: E402
from lbot.dn_app import handle                                 # noqa: E402
from lbot.orders import Place                                  # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan           # noqa: E402

H = 3600.0
PX = {"BTC": 80000.0, "ETH": 2400.0, "SOL": 100.0}


def _want(ctl, units: dict):
    """Pinned plans (the planner off): `units` per market, held since long ago (no min-hold in the way)."""
    for s in ctl.markets:
        u = units.get(s, 0.0)
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * PX[s], u, ctl.clock() - 10 * H)
    ctl._plan = lambda now: None


def _hold_first_place(ex):
    """The exchange's submit, with the FIRST order-placing call held until `gate` is set (its round trip). Every call
    is logged with the console state at the moment it reached the exchange."""
    real = ex.submit
    st = SimpleNamespace(gate=asyncio.Event(), held=asyncio.Event(), killed=False, calls=[])

    async def submit(ops):
        places = [a.op for a in ops if isinstance(a.op, Place)]
        st.calls.append((st.killed, places))
        if places and not st.held.is_set():
            st.held.set()
            await st.gate.wait()
        return await real(ops)
    ex.submit = submit
    return st


async def test_race_kill_during_an_entry_send_still_places_the_next_markets_entry(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    _want(ctl, {})
    await step(ctl, clock, txf, hlf, n=4)                       # warm: books, basis, health
    assert not tx.orders and not ctl.pair_risk.halted()
    _want(ctl, {"BTC": 0.002, "ETH": 0.05})                     # two markets to enter, one slice each
    st = _hold_first_place(tx)
    clock.advance(0.5)
    txf.touch()
    hlf.touch()
    assert not await ctl.safety_tick()
    tick = asyncio.create_task(ctl.tick())
    await asyncio.wait_for(st.held.wait(), 2.0)                 # BTC's entry is on its way
    out = await handle(SimpleNamespace(ctl=ctl), "kill")
    st.killed = True
    assert out.startswith("paused")
    st.gate.set()                                               # BTC's round trip ends
    await asyncio.wait_for(tick, 5.0)
    after = [op for killed, ops in st.calls if killed for op in ops if not op.reduce_only]
    assert not after, (
        f"`kill` was acknowledged ({out!r}) and the same tick then sent a new opening order: "
        f"{[(op.symbol, op.tag, op.size) for op in after]}; it rests until the next tick and can fill")
