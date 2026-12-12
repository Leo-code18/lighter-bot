"""Audit dec13, angle crash: random crash and restart of the real controller on two DnPaperExchange legs (see
_crash_harness.py). Exploration tool, not a finding: runs only with CRASH_FUZZ=1 (CRASH_SEEDS=a-b)."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _crash_harness import H, World, crash_cfg                      # noqa: E402

pytestmark = pytest.mark.skipif(not os.environ.get("CRASH_FUZZ"), reason="exploration: set CRASH_FUZZ=1")

FLAGS = ("paused", "flatten", "loss_halt", "exit_all", "urgent", "loss_flatten")


def flags(c):
    return {"paused": c.pair_risk.paused, "flatten": c.pair_risk.flatten, "loss_halt": c.pair_risk.loss_halt,
            "exit_all": c.exit_all, "urgent": c.urgent_flatten, "loss_flatten": c.loss_flatten}


async def crash_restart(w, log, why):
    b = w.crash()
    saved = b["saved"]
    lost = [f for ex in (w.tx, w.hl) for f in ex.fills if f.ts > float(saved.get("saved_at") or 0)]
    w.lost = getattr(w, "lost", 0) + len(lost)
    sl = saved["ledger"]
    if sl.get("epoch") == b["ledger"]["epoch"]:
        w.lost_tx = getattr(w, "lost_tx", 0) + b["ledger"]["tx_fills"] - sl["tx_fills"]
    else:
        log.append(("NOTE crash right after a week rolled, before a save", why, w.i))
    # funding hours booked after the last save are lost with it (the paper account rolls back with them)
    w.saved_marks = getattr(w, "saved_marks", []) + [(float(saved.get("saved_at") or 0), b["t"])]
    await w.restart()
    c = w.ctl
    await w.tick()
    a = flags(c)
    for k in FLAGS:
        if bool(b[k]) and not bool(a[k]):
            log.append(("HALT LOST", why, k, b[k], a[k], w.i))
    if b["boost"] != c.planner.boost.get("BTC") and b["boost"] == w.rule_dir():
        log.append(("DIRECTION LOST", why, b["boost"], c.planner.boost.get("BTC"), w.i))
    log.append((why, w.i, round(b["tx"], 6), round(b["hl"], 6), "->", round(w.tx.pos_units("BTC"), 6),
                round(w.hl.pos_units("BTC"), 6), "lost fills", len(lost)))


async def run_seed(tmp, mp, seed, n_events=10):
    over = {}
    if os.environ.get("CRASH_HEDGE") == "maker":
        over = {"hedge": {"mode": "maker_first", "maker_wait_s": 15.0}, "legging": {"max_s": 30.0}}
    if os.environ.get("CRASH_OUTAGE_MIN"):
        over["outage"] = {"flatten_after_min": float(os.environ["CRASH_OUTAGE_MIN"])}
    w = World(tmp, mp, seed=seed, cfg=crash_cfg(tmp, daily_loss=os.environ.get("CRASH_LOSS", 25.0), **over))
    rng = w.rng
    log = []
    w.venue_truth = bool(os.environ.get("CRASH_VENUE"))
    if os.environ.get("CRASH_LONGOUT"):
        n_events = max(n_events, 8)
    for _ in range(rng.randint(100, 300)):
        await w.tick()
    for _ in range(n_events):
        ev = rng.choice(["crash", "crash", "crash2", "outage", "kill", "flatten", "basis", "hours", "fillcrash",
                         "turncrash", "resume"] + (["longout"] * 4 if os.environ.get("CRASH_LONGOUT") else []))
        if ev == "longout":                                    # one venue down past outage.flatten_after_min
            which = rng.choice(["tx", "hl"])
            w.outage(which, 10 ** 6)
            k_crash = rng.randint(5, 120)
            for k in range(150):
                await w.tick(dt=5.0)
                if k == k_crash:
                    await crash_restart(w, log, f"crash in long outage of {which}")
                    w.outage(which, 10 ** 6)                   # still down after the restart
            log.append(("longout end", which, w.i, round(w.tx.pos_units("BTC"), 6), round(w.hl.pos_units("BTC"), 6),
                        w.ctl.urgent_flatten, w.ctl.pair_risk.paused))
            w.down.pop(which, None)
            (w.txf if which == "tx" else w.hlf).connected = True
            for _ in range(80):
                await w.tick()
            log.append(("after outage", w.i, round(w.tx.pos_units("BTC"), 6), round(w.hl.pos_units("BTC"), 6)))
            await crash_restart(w, log, "crash after outage flatten")
        elif ev == "crash":
            await crash_restart(w, log, "crash")
        elif ev == "crash2":
            await crash_restart(w, log, "crash2a")
            for _ in range(rng.randint(1, 6)):
                await w.tick()
            await crash_restart(w, log, "crash2b")
        elif ev == "outage":
            w.outage(rng.choice(["tx", "hl"]), rng.randint(4, 200))
            if rng.random() < 0.5:
                for _ in range(rng.randint(1, 30)):
                    await w.tick()
                await crash_restart(w, log, "crash in outage")
        elif ev == "kill":
            log.append(("kill", w.i, await w.console("kill")))
            if rng.random() < 0.6:
                await crash_restart(w, log, "crash after kill")
        elif ev == "flatten":
            log.append(("flatten", w.i, await w.console("flatten")))
            for _ in range(rng.randint(0, 6)):
                await w.tick()
            await crash_restart(w, log, "crash in flatten")
        elif ev == "resume":
            log.append(("resume", w.i, await w.console("resume")))
        elif ev == "basis":
            w.basis_bps += rng.choice([-60.0, 60.0, -120.0])
            for _ in range(rng.randint(1, 60)):
                await w.tick()
            if rng.random() < 0.5:
                await crash_restart(w, log, "crash in loss")
            w.basis_bps = 11.0
        elif ev == "hours":                                    # time passes (over the hour, 00:00 and Monday)
            for _ in range(rng.randint(30, 150)):
                await w.tick(dt=rng.choice([20.0, 40.0]))
            log.append(("hours", w.i, w.ctl.planner.boost.get("BTC"), w.rule_dir()))
        elif ev == "fillcrash":                                # right after a primary fill, before its hedge
            n0 = len(w.tx.fills)
            for _ in range(400):
                await w.tick()
                if len(w.tx.fills) > n0:
                    break
            await crash_restart(w, log, "crash after primary fill")
        elif ev == "turncrash":                                # in the middle of a direction change
            d0 = w.ctl.planner.boost.get("BTC")
            w.gap_sign = d0 if d0 else 1                       # a gap that pays the other direction
            w.gap_flip_p = 0.0
            for _ in range(400):
                await w.tick(dt=60.0)
                if w.ctl.planner.boost.get("BTC") != d0:
                    break
            for _ in range(rng.randint(1, 40)):
                await w.tick()
            await crash_restart(w, log, "crash in turn")
            w.gap_flip_p = 0.08
        for _ in range(rng.randint(3, 80)):
            await w.tick()
    await w.console("resume")
    await w.settle(900)
    p = w.problems()
    rd = w.rule_dir()
    if w.ctl.planner.boost.get("BTC") != rd:
        p.append(("direction differs from the rule", w.ctl.planner.boost.get("BTC"), rd))
    p += [x for x in log if x[0] in ("HALT LOST", "DIRECTION LOST")]
    # the ledger against a recount of the journal: every primary fill once (less the ones a crash rolled back)
    c = w.ctl
    j_fills = [r for r in w.journal("fill") if r["leg"] == "txflow"]
    eps = {}
    for r in w.journal("epoch"):
        eps[r["epoch"]] = r                                  # the last record of a week is that week's
    led = c.ledger.tx_fills + sum(r["tx_fills"] for e, r in eps.items() if e < c.ledger.epoch)
    if led != len(j_fills) - getattr(w, "lost_tx", 0) and not w.venue_truth:
        p.append(("ledger fills differ from the journal", led, len(j_fills), getattr(w, "lost_tx", 0)))
    # each funding hour per leg booked once
    seen = {}
    for r in w.journal("funding"):
        seen.setdefault((r["leg"], r.get("hour")), []).append(r)
    dup = {k: v for k, v in seen.items() if len(v) > 1}
    if dup and not w.venue_truth:
        p.append(("funding hour journalled twice", sorted(dup)[:4], getattr(w, "saved_marks", [])[:6]))
    return w, p, log


SEEDS = [int(x) for x in os.environ.get("CRASH_SEEDS", "0-5").split("-")]


async def test_crash_fuzz(tmp_path, monkeypatch):
    fails = []
    for seed in range(SEEDS[0], SEEDS[1] + 1):
        d = tmp_path / f"s{seed}"
        d.mkdir()
        with monkeypatch.context() as m:
            w, p, log = await run_seed(d, m, seed)
        print("SEED", seed, "crashes", w.crashes, "pos", w.tx.pos_units("BTC"), w.hl.pos_units("BTC"),
              "boost", w.ctl.planner.boost.get("BTC"), "problems", p)
        c = w.ctl
        print("  END plan", c.plans["BTC"].__dict__, "goal", c.goal_units("BTC"), "halted", c.pair_risk.halted(),
              "exit_all", c.exit_all, "hold", c.hold_only, "delever", c.delever, "why", c.why.get("BTC"),
              "eq", c.tx.equity(), c.hl.equity(), "target", c.total_target_usd())
        for x in log:
            print("   ", x)
        if p:
            fails.append((seed, p))
    assert not fails, fails
