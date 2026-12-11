"""Audit dec12d, area "console": the operator's commands arriving at awkward moments.

Each failing test is one finding. Paper exchanges and a fake clock only; STOP files only inside tmp_path."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step     # noqa: E402
from lbot.dn_app import handle                                 # noqa: E402
from lbot.strategies import dn_gap                             # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, MarketPlan   # noqa: E402

H = 3600.0
HOUR0 = 1_800_000_000 // 3600 * 3600


def hold(tx_ex, hl_ex, sym, units, hedge_units=None, px=80000.0):
    for ex, u in ((tx_ex, units), (hl_ex, -units if hedge_units is None else hedge_units)):
        ex.restore({"capital": ex.capital, "pos": {sym: {"size": u, "avg_px": px, "n_fills": 1}} if u else {}})


def pin(ctl, units, px=80000.0):
    """A plan that wants what is held, so nothing but the commands under test moves the legs."""
    for s in ctl.markets:
        u = units if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan((u > 0) - (u < 0), abs(u) * px, u, ctl.clock() - 10 * H)
    ctl._plan = lambda now: None


# ------------------------------------------------------------------------------------------- console-1
async def test_kill_does_not_abort_the_flatten_of_a_loss_halt_carried_over_midnight(tmp_path):
    """12 Dec audit 2, clock-5 fix: a loss past the limit that held over 00:00 UTC exits "as a same-day halt does"
    (reduce-only IOC flatten). A same-day loss halt keeps flattening whatever the console says (`flattening` reads
    loss_halt directly). The carried one rides on pause + flatten, and `kill` sets flatten False: the flatten stops,
    the pair stays open, and the halt is gone from every flag but exit_all (which `resume` clears too)."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)                          # the day starts: start equity set
    pr = ctl.pair_risk
    eq = ctl.trusted_equity()
    assert eq is not None and pr.start_equity is not None
    limit = float(pr.p["daily_loss_usd"])
    now = clock()
    # what _day hands over at midnight: (seen, the old day's start, until); the old day's start is well above eq
    ctl._loss_carry = (now - float(ctl.d["loss_confirm_s"]) - 1.0, eq + limit + 5.0, now + 60.0)
    ctl._carried_loss(now, eq)
    assert pr.paused and pr.flatten and ctl.exit_all       # the carried halt: flatten until `resume`
    out = await handle(SimpleNamespace(ctl=ctl), "kill")
    assert out.startswith("paused")
    await step(ctl, clock, txf, hlf, n=20)
    # a same-day loss halt would have flattened both legs by now (see the control below)
    assert tx.pos_units("BTC") == 0.0 and hl.pos_units("BTC") == 0.0, \
        f"loss-halt flatten aborted by `kill`: tx {tx.pos_units('BTC')} hl {hl.pos_units('BTC')}"


async def test_control_kill_during_a_same_day_loss_halt_still_flattens(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    ctl.pair_risk.loss_halt = "daily loss -999 USD <= -50"
    await step(ctl, clock, txf, hlf)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=20)
    assert tx.pos_units("BTC") == 0.0 and hl.pos_units("BTC") == 0.0


# ------------------------------------------------------------------------------------------- console-2
@pytest.mark.xfail(strict=False, reason="console-2: judged not a fault by the skeptic (the end state is hedged and "
                                        "paused); not changed")
async def test_resume_refused_for_the_stop_file_keeps_the_outage_flatten(tmp_path):
    """`resume` while STOP is present answers "STOP file still present: delete it first", but has already cleared
    urgent_flatten, exit_all and the console flatten, and saved that. Once STOP is deleted the bot is paused again
    ("STOP file was present"), but the outage flatten is forgotten: the leg that came back is not closed, and the
    hedger re-opens the leg the outage flatten had closed (the exits-4 symptom, through the console)."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    # the primary was unreachable, the hedge leg was flattened; the primary is back with its position
    hold(tx, hl, "BTC", 0.01, hedge_units=0.0)
    pin(ctl, 0.01)
    ctl.urgent_flatten = True
    ctl.pair_risk.paused = "txflow unreachable 5 min: the hedge leg is being flattened; check both venues, then `resume`"
    ctl._sync_halts()
    stop = Path(cfg["_root"]) / "STOP"
    stop.write_text("")
    await step(ctl, clock, txf, hlf)
    assert ctl.stopped
    out = ctl.resume()
    assert "STOP file still present" in out                 # the operator reads: refused, delete STOP first
    stop.unlink()
    await step(ctl, clock, txf, hlf, n=20)
    assert hl.pos_units("BTC") == 0.0, f"the hedger re-opened the flattened leg: hl {hl.pos_units('BTC')}"
    assert tx.pos_units("BTC") == 0.0, f"the outage flatten was forgotten: tx {tx.pos_units('BTC')}"


# ------------------------------------------------------------------------------------------- console-3
def gap_cfg(tmp_path, directions, window_h=24, lead=3):
    return make_cfg(tmp_path, primary_env="rh", hedge_env="mainnet", alloc={"mode": "equal", "max_weight": 1.0},
                    boost={"directions": directions, "auto": {"window_h": window_h, "lead": lead}},
                    funding={"settled": True})


def feed(ctl, sym, hours, px=80000.0):
    ctl.note_settled(TX, sym, {h: (p, px * p / 100.0) for h, (p, _) in hours.items()})
    ctl.note_settled(HEDGE, sym, {h: (q, px * q / 100.0) for h, (_, q) in hours.items()})


def history(last_hour, gaps, base=0.0010):
    n = len(gaps)
    return {last_hour - (n - 1 - i) * 3600: (base + g, base) for i, g in enumerate(gaps)}


@pytest.mark.xfail(strict=False, reason="console-3: judged not a fault by the skeptic (the rule's hysteresis resumes "
                                        "from the held direction); not changed")
async def test_boost_auto_hands_back_to_the_rule_s_direction_not_the_console_s(tmp_path):
    """`boost BTC auto` ("back to the hourly rule") resumes the count with the CONSOLE's direction as the rule's
    previous direction. Inside the lead band the rule never turns, so the console's direction is kept for as long
    as the count stays in the band (days), while the rule itself, on the very same settled hours, holds the other
    one. The same history must give the same answer (test_dn_gap: "nothing depends on when the bot looked")."""
    from dn_fixtures import tick_all
    clock = Clock(float(HOUR0) + 60.0)
    ctl, txf, hlf, *_ = build_pair(tmp_path, clock, gap_cfg(tmp_path, {"BTC": 1}), carry=0.0)
    gaps = [0.0004] * 8 + [-0.0004] * 5 + [0.0] * 11            # lead +8 turns it SHORT, then back to +3: SHORT stays
    feed(ctl, "BTC", history(HOUR0, gaps))
    await tick_all(ctl)
    assert ctl.planner.boost["BTC"] == -1 and ctl.gap_lead["BTC"] == 3
    app = SimpleNamespace(ctl=ctl)
    await handle(app, "boost BTC long")                          # the operator overrides for a while
    out = await handle(app, "boost BTC auto")                    # ... and hands it back
    assert "back to the hourly rule" in out
    clock.advance(H)
    txf.touch()
    hlf.touch()
    feed(ctl, "BTC", {HOUR0 + 3600: (0.0010, 0.0010)})           # one more settled hour, no gap
    await tick_all(ctl)
    rule = dn_gap.replay(gaps + [0.0], start=1, window_h=24, lead=3)[-1]
    assert rule == -1
    assert ctl.planner.boost["BTC"] == rule, \
        f"after `auto` the pair holds {ctl.planner.boost['BTC']:+d}, the rule on the same hours {rule:+d}"


async def test_control_the_carried_loss_halt_flattens_without_kill(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    eq = ctl.trusted_equity()
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    now = clock()
    ctl._loss_carry = (now - float(ctl.d["loss_confirm_s"]) - 1.0, eq + limit + 5.0, now + 60.0)
    ctl._carried_loss(now, eq)
    await step(ctl, clock, txf, hlf, n=20)
    assert tx.pos_units("BTC") == 0.0 and hl.pos_units("BTC") == 0.0


# ------------------------------------------------------------------------------------------- console-4
async def test_kill_with_a_partly_filled_entry_leaves_the_hedge_smaller_than_the_position(tmp_path):
    """`kill` ("keep the hedged positions") cancels the resting entry blindly (_cancel_work). After a partial fill
    on a hedge leg with a coarser step (XRP, NVDA, ... on Lighter Core), the primary is off the pair grid: the hedge
    can only match the floor, and for as long as the pause lasts every hour counts as underhedged (Lighter's rule
    wants a hedge "the same or larger"). _execute's own cancel paths keep such a remainder (12 Dec hedge-1/combo-1);
    the kill path does not, and nothing tops it up until `resume`."""
    from dn_fixtures import sell_through
    from test_dn_pair_step import COARSE, one_market
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg, hedge_specs=COARSE)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf, n=2)
    o = [o for o in tx.orders.values() if o.status == "open"]
    assert o and not o[0].is_ask, o
    sell_through(txf, "BTC", o[0].price - 1.0, size=0.0013)         # a partial fill of the entry slice
    await step(ctl, clock, txf, hlf, n=2)
    assert tx.pos_units("BTC") == pytest.approx(0.0013) and hl.pos_units("BTC") == pytest.approx(-0.001)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=120)                          # a minute paused
    t, h = tx.pos_units("BTC"), hl.pos_units("BTC")
    assert not [x for x in tx.orders.values() if x.status == "open"]
    assert abs(t + h) < 1e-9 and ctl.on_pair_grid("BTC", t), f"legs unequal while killed: tx {t} hl {h}"


# ------------------------------------------------------------------------------------------- console-5
async def test_exit_while_paused_promises_an_exit_that_resume_then_cancels(tmp_path):
    """`kill` then `exit`: the reply says "maker orders take every market to flat", but the pause blocks every
    primary order, so nothing exits; and `resume`, the only way out of the pause, clears exit_all too. The operator
    is told the pair is exiting while it stays open, and the exit can never run as typed."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    app = SimpleNamespace(ctl=ctl)
    await handle(app, "kill")
    out = await handle(app, "exit")
    await step(ctl, clock, txf, hlf, n=40)
    exiting = tx.pos_units("BTC") < 0.01 or any(o.status == "open" for o in tx.orders.values())
    warned = "pause" in out.lower() or "resume" in out.lower() and "first" in out.lower()
    assert exiting or warned, f"reply {out!r}, yet nothing exits: tx {tx.pos_units('BTC')} (paused={ctl.pair_risk.paused!r})"
    await handle(app, "resume")
    assert warned or ctl.exit_all or exiting, "resume cleared the exit that never ran"


# ------------------------------------------------------------------------------------------- probes
async def test_probe_read_commands_survive_an_outage_and_empty_books(tmp_path):
    from lbot.markets import Book
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    await step(ctl, clock, txf, hlf)
    txf.connected = False
    for s in list(txf.books):
        txf.books[s] = Book(txf.specs[s])
    clock.advance(120)
    hlf.touch()
    await ctl.safety_tick()
    await ctl.tick()
    app = SimpleNamespace(ctl=ctl)
    for c in ("status", "pos", "orders", "plan", "ledger", "risk", "tuning", "help"):
        out = await handle(app, c)
        assert isinstance(out, str) and out, c


async def test_probe_state_round_trip_after_each_command(tmp_path):
    clock = Clock()
    for seq in (["kill"], ["flatten"], ["exit"], ["kill", "exit"], ["flatten", "kill"], ["exit", "resume"],
                ["market off BTC"], ["flatten", "resume"]):
        root = tmp_path / "_".join(x.replace(" ", "-") for x in seq)
        root.mkdir()
        cfg = make_cfg(root)
        ctl, txf, hlf, tx, hl = build_pair(root, clock, cfg)
        hold(tx, hl, "BTC", 0.01)
        ctl.urgent_flatten = False
        for line in seq:
            await handle(SimpleNamespace(ctl=ctl), line)
        a = (ctl.pair_risk.paused, ctl.pair_risk.flatten, ctl.exit_all, ctl.urgent_flatten, sorted(ctl.disabled))
        again, *_ = build_pair(root, clock, cfg)
        b = (again.pair_risk.paused, again.pair_risk.flatten, again.exit_all, again.urgent_flatten,
             sorted(again.disabled))
        assert a == b, (seq, a, b)
        assert again.flattening == bool(again.pair_risk.paused and again.pair_risk.flatten), seq


# ------------------------------------------------------------------------------------------- console-6
@pytest.mark.xfail(strict=False, reason="console-6 is fixed the other way the skeptic gave: `boost ETH long` for a "
                                        "market not in dn.boost.directions is now REFUSED (naming the config key), so "
                                        "this test's premise that it is accepted no longer holds; see "
                                        "test_super_console_fixes.py::test_console6_*")
async def test_console_direction_on_a_market_the_rule_does_not_list_is_lost_by_a_restart(tmp_path):
    """Under the hourly rule `boost ETH long` is accepted for a market in `markets` but not in dn.boost.directions
    ("the hourly rule leaves it alone until `boost ETH auto`"; set_boost: "also across restarts"). save_state writes
    it, but _restore_boost drops every direction of a market the CONFIG does not list: after a restart ETH has no
    direction, and the planner exits the position the operator asked for."""
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    assert "ETH" in cfg["markets"] and "ETH" not in cfg["dn"]["boost"]["directions"]
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    out = await handle(SimpleNamespace(ctl=ctl), "boost ETH long")
    assert "leaves it alone" in out and ctl.planner.boost.get("ETH") == 1
    again, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    assert again.planner.boost.get("ETH") == 1 and "ETH" in again.boost_manual, \
        f"console direction of ETH lost by a restart: {again.planner.boost}, manual {again.boost_manual}"


# ------------------------------------------------------------------------------------------- probes 2
async def test_probe_outage_flatten_restored_then_resume_ends_hedged(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01, hedge_units=0.0)
    ctl.plans["BTC"] = MarketPlan(1, 800.0, 0.01, clock() - 10 * H)
    ctl.urgent_flatten = True
    ctl.pair_risk.paused = "txflow unreachable 5 min"
    ctl.save_state()
    again, txf, hlf, tx2, hl2 = build_pair(tmp_path, clock, cfg)
    hold(tx2, hl2, "BTC", 0.01, hedge_units=0.0)
    again.sync_plans_to_positions()
    assert again.urgent_flatten and again.flattening
    again._plan = lambda now: None
    await step(again, clock, txf, hlf, n=4)
    assert hl2.pos_units("BTC") == 0.0                     # never re-opened while flattening
    msg = again.resume()
    assert msg == "resumed"
    await step(again, clock, txf, hlf, n=60)
    t, h = tx2.pos_units("BTC"), hl2.pos_units("BTC")
    print("after resume", t, h, again.plans["BTC"])
    assert abs(t + h) < 1e-9
    assert not again.urgent_flatten and not again.flattening and again.pair_risk.paused is None


async def test_probe_kill_resume_in_the_middle_of_a_turn(tmp_path):
    from dn_fixtures import buy_through, sell_through, tick_all
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, {"BTC": -1})
    cfg["markets"] = ["BTC"]
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg, carry=0.0)
    hold(tx, hl, "BTC", -0.01)
    ctl.plans["BTC"] = MarketPlan(-1, 800.0, -0.01, clock() - 10 * H)
    feed(ctl, "BTC", history(HOUR0, [-0.0004] * 24))           # the rule turns LONG
    app = SimpleNamespace(ctl=ctl)
    killed = False
    for i in range(400):
        await step(ctl, clock, txf, hlf)
        for o in [o for o in tx.orders.values() if o.status == "open"]:
            (buy_through if o.is_ask else sell_through)(txf, "BTC", o.price + (1.0 if o.is_ask else -1.0),
                                                        size=min(o.size, 0.0013))
        if not killed and -0.01 < tx.pos_units("BTC") < -0.003:
            await handle(app, "kill")
            killed = True
            k_at = i
        if killed and i == k_at + 30:
            await handle(app, "resume")
    t, h = tx.pos_units("BTC"), hl.pos_units("BTC")
    print("end", t, h, ctl.plans["BTC"], ctl.planner.boost)
    assert killed and t > 0 and abs(t + h) < 1e-9 and abs(t - ctl.plans["BTC"].units) < 0.0002
    assert not [o for o in hl.orders.values() if o.status == "open"]
