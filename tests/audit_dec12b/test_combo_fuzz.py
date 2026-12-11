"""Audit combo (12 Dec, second pass): the order core driven end to end with random partial fills, price moves,
turns, reversals, exits, trims and restarts. Exploration tool, not a finding: it runs only with COMBO_FUZZ=1 (its
coarse failures are combo-1, test_combo_offgrid.py; fine-step maker-hedge seeds end with a hedge remainder under the
venue's own $10 minimum, which no order can trade). test_turn_with_restarts passes on HEAD."""
import os
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import Clock, build_pair, buy_through, sell_through, step   # noqa: E402
from test_dn_pair_step import COARSE, one_market                   # noqa: E402
from lbot.markets import MarketSpec                                 # noqa: E402
from lbot.orders import Cancel, Modify, Place                       # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, MarketPlan     # noqa: E402

pytestmark = pytest.mark.skipif(not os.environ.get("COMBO_FUZZ"), reason="exploration fuzz: set COMBO_FUZZ=1")

SPECS = {"coarse": (None, COARSE), "fine": (None, None),
         "lighter": (MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0), {**dn_fixtures.HL_SPECS,
                                                               "BTC": MarketSpec("BTC", 0, 1, 4, 0.0001, 10.0)})}


class World:
    def __init__(self, tmp_path, kind, monkeypatch, boost=True, mode="maker"):
        txs, hls = SPECS[kind]
        if txs is not None:
            monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": txs})
        self.tmp, self.hls, self.boost = tmp_path, hls, boost
        self.clock = Clock()
        if mode == "taker":
            self.cfg = one_market(tmp_path, primary_env="dydx",
                                  entry={"mode": "taker", "taker_slip_bps": 40.0, "taker_depth_frac": 0.5})
            self.cfg["risk"]["max_dev_bps"], self.cfg["risk"]["max_spread_bps"] = 150.0, 60.0
        elif mode == "makerhedge":
            self.cfg = one_market(tmp_path, hedge={"mode": "maker_first", "maker_wait_s": 20.0},
                                  legging={"max_s": 30.0})
        else:
            self.cfg = one_market(tmp_path)
        self.px = 80000.0
        self.sent = []
        self.bad = []
        self.build()

    def build(self, positions=None):
        self.ctl, self.txf, self.hlf, self.tx, self.hl = build_pair(self.tmp, self.clock, self.cfg,
                                                                    hedge_specs=self.hls)
        c = self.ctl
        c._plan = lambda now: None
        if positions:
            for ex, u in ((self.tx, positions[0]), (self.hl, positions[1])):
                ex.restore({"capital": ex.capital, "pos": {"BTC": {"size": u, "avg_px": self.px, "n_fills": 1}}
                            if u else {}})
        self.prices()
        real = c.send

        async def send(leg, ops, *a, **kw):
            for op in ops:
                self.sent.append((self.i, leg.name, op))
                if isinstance(op, Place) and leg is c.tx and op.tag in ("entry", "exit"):
                    pos = c.tx.exchange.pos_units("BTC")
                    plan = c.plans["BTC"].units
                    signed = -op.size if op.is_ask else op.size
                    after = pos + signed
                    if op.reduce_only and op.size > abs(pos) + 1e-12:
                        self.bad.append(("reduce-only above the position", self.i, op.size, pos))
                    if not op.reduce_only and abs(after) > abs(plan) + c.pair_step("BTC") + 1e-9 \
                            and not c.exit_all:
                        self.bad.append(("entry past the plan", self.i, op.size, pos, plan))
                    if not op.reduce_only and pos and (after > 0) == (pos > 0) and abs(after) < abs(pos) - 1e-12:
                        self.bad.append(("non reduce-only close", self.i, op.size, pos, plan))
            return await real(leg, ops, *a, **kw)
        c.send = send

    def prices(self):
        self.txf.set("BTC", self.px, self.px + 0.1)
        self.hlf.set("BTC", self.px + 90.0, self.px + 91.0)

    def set_boost(self, d):
        if self.boost:
            self.ctl.planner.boost_on = True
            self.ctl.planner.boost = {"BTC": d}

    async def restart(self):
        c = self.ctl
        await c.cancel_all("shutdown")
        c.save_state()
        boost = dict(c.planner.boost)
        pos = (self.tx.pos_units("BTC"), self.hl.pos_units("BTC"))
        self.build(pos)
        if self.boost:
            self.ctl.planner.boost_on = True
            self.ctl.planner.boost = boost
        self.ctl.sync_plans_to_positions()

    async def tick(self, rng, fill_p=0.6):
        c = self.ctl
        if self.i % 20 == 0:
            c.fb.update(TX, "BTC", -0.001)
            c.fb.update(HEDGE, "BTC", 0.001)
        await step(c, self.clock, self.txf, self.hlf, n=1)
        for o in [o for o in self.tx.orders.values() if o.status == "open"]:
            if rng.random() < fill_p:
                q = min(o.size, rng.choice([0.0001, 0.00013, 0.0007, 0.001, 0.0023, o.size]))
                (buy_through if o.is_ask else sell_through)(self.txf, "BTC", o.price + (1.0 if o.is_ask else -1.0),
                                                            size=q)
        for o in [o for o in self.hl.orders.values() if o.status == "open" and o.tif != "ioc"]:
            if rng.random() < fill_p:
                (buy_through if o.is_ask else sell_through)(self.hlf, "BTC", o.price + (1.0 if o.is_ask else -1.0),
                                                            size=o.size)
        self.i += 1

    def plan(self, units):
        self.ctl.plans["BTC"] = MarketPlan((units > 0) - (units < 0), abs(units) * self.px, units, self.clock())
        self.ctl.why["BTC"] = "test"


async def run_seed(tmp_path, monkeypatch, kind, seed, events=6, restarts=True, trims=True, mode="maker"):
    rng = random.Random(seed)
    w = World(tmp_path, kind, monkeypatch, mode=mode)
    w.i = 0
    side = rng.choice([1, -1])
    w.set_boost(side)
    w.plan(side * rng.choice([0.02, 0.0125, 0.03, 0.0087]))
    for _ in range(rng.randint(150, 400)):
        await w.tick(rng)
    log = []
    for _ in range(events):
        ev = rng.choice(["turn", "turn", "reverse", "exit", "resize", "price", "restart", "trim"])
        if ev == "restart" and not restarts or ev == "trim" and not trims:
            continue
        if ev in ("turn", "reverse"):
            side = -side
            w.set_boost(side)
            w.plan(side * rng.choice([0.02, 0.0125, 0.03, 0.0087]))
        elif ev == "exit":
            w.plan(0.0)
        elif ev == "resize":
            p = w.ctl.plans["BTC"].units
            if p:
                w.plan(p * rng.choice([0.5, 0.8, 1.3]))
        elif ev == "price":
            w.px += rng.choice([-40.0, -7.0, 7.0, 40.0])
            w.prices()
        elif ev == "restart":
            await w.restart()
        elif ev == "trim":
            w.ctl._apply_trim(rng.choice([0.5, 0.8, 0.9]), "delever: test", w.clock())
        log.append((w.i, ev, w.ctl.plans["BTC"].units, round(w.tx.pos_units("BTC"), 6)))
        for _ in range(rng.randint(3, 120)):
            await w.tick(rng)
    for _ in range(1500):
        await w.tick(rng, fill_p=0.8)
    n = len(w.sent)
    for _ in range(200):
        await w.tick(rng, fill_p=0.8)
    late = [(i, leg, op) for i, leg, op in w.sent[n:] if isinstance(op, (Place, Modify, Cancel))]
    return w, log, late


def end_problems(w, late):
    c = w.ctl
    tx_u, hl_u = w.tx.pos_units("BTC"), w.hl.pos_units("BTC")
    g = c.pair_step("BTC")
    goal = c.goal_units("BTC")
    out = list(w.bad)
    if out or late or abs(goal - tx_u) > 0.002:
        out.append(("state", c.cooldown_until - w.clock(), c.entry_blockers("BTC", 0.001 if goal > tx_u else -0.001),
                    c.exit_all, c.halted if hasattr(c, "halted") else None))
    if late:
        out.append(("churn", len(late), late[:4]))
    if abs(hl_u + tx_u) > max(w.ctl.hl.specs["BTC"].step, 1e-9) + 1e-9:
        out.append(("legs differ", tx_u, hl_u))
    if tx_u and not c.on_pair_grid("BTC", tx_u):
        out.append(("off the pair grid", tx_u))
    if abs(goal - tx_u) * w.px > max(c.min_usd(c.tx, "BTC"), c.min_usd(c.hl, "BTC")) + g * w.px:
        out.append(("goal not reached", goal, tx_u))
    rest = [o for o in w.tx.orders.values()] + [o for o in w.hl.orders.values()]
    if rest:
        out.append(("orders left", rest))
    return out


import os
SEEDS = [int(x) for x in os.environ.get("COMBO_SEEDS", "0-11").split("-")]


@pytest.mark.parametrize("mode", os.environ.get("COMBO_MODES", "maker").split(","))
@pytest.mark.parametrize("kind", os.environ.get("COMBO_KINDS", "coarse,fine,lighter").split(","))
async def test_fuzz(tmp_path, monkeypatch, kind, mode):
    fails = []
    for seed in range(SEEDS[0], SEEDS[1] + 1):
        d = tmp_path / f"s{seed}"
        d.mkdir()
        with monkeypatch.context() as m:
            w, log, late = await run_seed(d, m, kind, seed, mode=mode)
            p = end_problems(w, late)
        if p:
            fails.append((seed, p, log))
    for f in fails:
        print("FAIL", kind, mode, f)
    assert not fails


@pytest.mark.parametrize("every", [7, 23])
@pytest.mark.parametrize("kind", ["coarse", "fine", "lighter"])
async def test_turn_with_restarts(tmp_path, monkeypatch, kind, every):
    rng = random.Random(every)
    w = World(tmp_path, kind, monkeypatch)
    w.i = 0
    w.set_boost(1)
    w.plan(0.02)
    for _ in range(300):
        await w.tick(rng)
    w.set_boost(-1)
    w.plan(0.0)                                   # the turn's exit first, as the planner does it
    for k in range(600):
        if k == 30:
            w.plan(-0.02)                         # then the way back in, the other way round
        if k % every == every - 1 and k < 450:
            await w.restart()
        await w.tick(rng)
    for _ in range(800):
        await w.tick(rng, fill_p=0.8)
    n = len(w.sent)
    for _ in range(200):
        await w.tick(rng, fill_p=0.8)
    late = [(i, leg, op) for i, leg, op in w.sent[n:] if isinstance(op, (Place, Modify, Cancel))]
    p = end_problems(w, late)
    print(kind, every, w.tx.pos_units("BTC"), w.hl.pos_units("BTC"), w.ctl.plans["BTC"], p)
    assert not p
