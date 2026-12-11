"""Audit dec12e, area ro: exploration (the real PairController on two DnPaperExchange legs, as dn_app builds them for
a Lighter pair: eat_s on, reduce-only cap, book resyncs). Runs only with RO_EXPLORE=1."""
import os
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec12b"))

import dn_fixtures                                                  # noqa: E402
from lbot.dn_app import DnPaperExchange                             # noqa: E402
import test_combo_fuzz as cf                                        # noqa: E402

pytestmark = pytest.mark.skipif(not os.environ.get("RO_EXPLORE"), reason="exploration: RO_EXPLORE=1")


class DPX(DnPaperExchange):
    def __init__(self, feed, specs, *a, mmr=0.012, **kw):
        super().__init__(feed, specs, *a, mmr_by_sym={s: mmr for s in specs}, eat_s=30.0, **kw)


async def run(tmp_path, monkeypatch, kind, seed, resets=True, flattens=True):
    monkeypatch.setattr(dn_fixtures, "PaperExchange", DPX)
    rng = random.Random(seed)
    w = cf.World(tmp_path, kind, monkeypatch, mode=os.environ.get("RO_MODE", "maker"))
    w.i = 0
    side = rng.choice([1, -1])
    w.set_boost(side)
    w.plan(side * rng.choice([0.02, 0.0125, 0.03]))
    down = {}
    log = []

    async def tick(fill_p=0.6):
        if resets and rng.random() < 0.03:
            f = rng.choice([w.txf, w.hlf])
            f.books["BTC"].reset()
            down[id(f)] = (f, w.i + rng.randint(1, int(os.environ.get('RO_DOWN', '8'))))
        for k, (f, until) in list(down.items()):
            if w.i >= until:
                del down[k]
                w.prices()
        if os.environ.get("RO_CANCEL") and rng.random() < 0.04:
            await w.ctl.cancel_all("test: frozen")
        if os.environ.get("RO_TRIM") and rng.random() < 0.01:
            w.ctl._apply_trim(rng.choice([0.5, 0.8]), "delever: test", w.clock())
        await w.tick(rng, fill_p)

    for _ in range(rng.randint(150, 300)):
        await tick()
    for _ in range(6):
        ev = rng.choice(["turn", "turn", "exit", "flatten", "price"])
        if ev == "flatten" and not flattens:
            continue
        if ev == "turn":
            side = -side
            w.set_boost(side)
            w.plan(side * rng.choice([0.02, 0.0125, 0.03]))
        elif ev == "exit":
            w.plan(0.0)
        elif ev == "price":
            w.px += rng.choice([-40.0, 40.0])
            w.prices()
        elif ev == "flatten":
            pr = w.ctl.pair_risk
            pr.paused, pr.flatten = "flatten from console", True
            for _ in range(rng.randint(1, 40)):
                await tick()
            w.ctl.resume()
            w.plan(0.0)
        log.append((w.i, ev, round(w.tx.pos_units("BTC"), 6), round(w.hl.pos_units("BTC"), 6)))
        for _ in range(rng.randint(3, 120)):
            await tick()
    resets_ = False
    for f, _ in down.values():
        pass
    w.prices()
    down.clear()
    for _ in range(1500):
        await w.tick(rng, fill_p=0.8)
    n = len(w.sent)
    for _ in range(200):
        await w.tick(rng, fill_p=0.8)
    late = [x for x in w.sent[n:]]
    return w, log, late


@pytest.mark.parametrize("kind", ["fine", "lighter", "coarse"])
async def test_explore(tmp_path, monkeypatch, kind):
    fails = []
    for seed in range(int(os.environ.get("RO_S", "0")), int(os.environ.get("RO_N", "8"))):
        d = tmp_path / f"s{seed}"
        d.mkdir()
        with monkeypatch.context() as m:
            w, log, late = await run(d, m, kind, seed)
            p = cf.end_problems(w, late)
        if p:
            fails.append((seed, p, log))
    for f in fails:
        print("FAIL", kind, f)
    assert not fails
