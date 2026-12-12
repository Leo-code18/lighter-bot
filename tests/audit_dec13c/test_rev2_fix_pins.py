"""rev2 fixes (13 Dec audit 6): pins of what each fix must keep, next to the audit's own tests.

Paper exchanges and a fake clock only."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step                   # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402

H = 3600.0


def _one_sided(feed, sym, bid, size=50.0):
    sp = feed.specs[sym]
    feed._n += 1
    feed.books[sym].snapshot({"bids": [{"price": f"{bid:.{sp.price_dec}f}", "size": f"{size:.{sp.size_dec}f}"}],
                              "asks": [], "nonce": feed._n}, feed.clock())
    feed.last_msg = feed.clock()


def _naked_hedge(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    tx.restore({"capital": 1000.0, "pos": {"BTC": {"size": 0.0385, "avg_px": 80000.0, "n_fills": 1}}})
    hl.restore({"capital": 1000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = 0.0385 if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if u else 0, u * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    recs = []
    write = ctl.journal.write

    def keep(kind, **k):
        recs.append(kind)
        return write(kind, **k)

    ctl.journal.write = keep
    return clock, ctl, txf, hlf, recs


async def test_rev2_1_pin_a_cut_that_cannot_be_sent_is_not_counted_until_it_can(tmp_path, caplog):
    clock, ctl, txf, hlf, recs = _naked_hedge(tmp_path)
    _one_sided(hlf, "BTC", 80090.0)
    with caplog.at_level(logging.ERROR, logger="lbot.dn"):
        await step(ctl, clock, txf, hlf, s=0.5, n=40 + 240)          # past legging.max_s, then two minutes more
    assert ctl.naked_usd("BTC") > ctl.tol("BTC")
    assert ctl.ledger.forced_flattens == 0 and "leg_flatten" not in recs, "nothing was sent: no forced flatten"
    said = [r for r in caplog.records if "cannot trade" in r.getMessage()]
    assert 1 <= len(said) <= 3, len(said)                            # said, at most once a minute
    assert "legging-cooldown" in ctl.entry_blockers("SOL", 0.1)      # entries stay blocked all along
    hlf.set("BTC", 80090.0, 80091.0)                                 # the asks are back: the cut can go out
    await step(ctl, clock, txf, hlf, s=0.5, n=20)
    assert ctl.naked_usd("BTC") <= ctl.tol("BTC")
    assert ctl.ledger.forced_flattens == 1 and recs.count("leg_flatten") == 1


async def test_rev2_1_pin_a_cut_that_can_go_out_is_counted_at_once_as_before(tmp_path):
    clock, ctl, txf, hlf, recs = _naked_hedge(tmp_path)                # both books whole: the guard cuts the hedge
    ctl._hedge = _no_hedge
    await step(ctl, clock, txf, hlf, s=0.5, n=40)
    assert ctl.naked_usd("BTC") <= ctl.tol("BTC")
    assert ctl.ledger.forced_flattens == 1 and recs.count("leg_flatten") == 1


async def _no_hedge(sym, now):
    return None


def test_rev2_3_pin_the_capped_entry_keeps_its_min_hold_then_exits_when_it_ends(tmp_path):
    from test_dn_gap import HOUR0, feed, gap_cfg, history, hold
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, {"BTC": -1}, window_h=48, lead=6)
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.0)
    started = clock() - 1.5 * H
    ctl.plans["BTC"] = MarketPlan(-1, 300.0, -0.00375, started)
    hold(tx_ex, hl_ex, "BTC", -0.001)
    feed(ctl, "BTC", history(HOUR0, [0.0] * 40 + [-0.0004] * 8))
    ctl._settle(clock())
    ctl._plan(clock())
    p = ctl.plans["BTC"]
    assert p.dir == -1 and abs(p.units + 0.001) < 1e-12 and p.changed_at == started   # the min hold runs on
    assert abs(p.usd - 80.0) < 1e-6                                                    # usd in proportion
    hold_h = ctl.planner.turn["min_hold_h"]
    clock.advance(hold_h * H)                                                          # the hold is over
    txf.touch()
    hlf.touch()
    ctl._plan(clock())
    assert ctl.plans["BTC"].dir == 0, "the min-hold exit is still taken when the hold ends"


async def test_rev2_4_pin_the_one_sided_part_comes_before_the_halt_part_and_only_while_a_book_lacks_a_side(
        tmp_path, caplog):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    for ex, u in ((tx, 0.003), (hl, -0.003)):
        ex.restore({"capital": ex.capital, "pos": {"BTC": {"size": u, "avg_px": 80000.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = 0.003 if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if u else 0, u * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    await step(ctl, clock, txf, hlf, n=3)
    whole = ctl.status_line()
    assert "one-sided" not in whole and whole.split(" | ")[-1].startswith("halt no")
    _one_sided(hlf, "ETH", 2402.6)                      # a market not held: not named
    _one_sided(hlf, "BTC", 80090.0)
    ctl.exit_all = True
    caplog.set_level(logging.WARNING, logger="lbot.dn")
    await step(ctl, clock, txf, hlf, s=5.0, n=24 * 3)   # 6 minutes
    parts = ctl.status_line().split(" | ")
    assert "BTC hedge book one-sided: exits wait" in parts and not any(p.startswith("ETH hedge") for p in parts)
    assert parts[-1].startswith("halt no"), parts[-1]  # the halt part stays last ("halt no EXIT" here)
    held = [r for r in caplog.records if "BTC exit held" in r.getMessage()]
    assert 1 <= len(held) <= 7, len(held)              # once a minute at most
    hlf.set("BTC", 80090.0, 80091.0)
    hlf.set("ETH", 2402.6, 2402.7)
    assert "one-sided" not in ctl.status_line()


async def test_rev2_5_pin_the_revert_exit_still_fires_once_the_average_is_warm(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, entry={"basis_k": 1.0, "basis_exit_on_revert": True})
    cfg["dn"]["entry"]["basis_warm_s"] = 300.0
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    for ex, u in ((tx, 0.003), (hl, -0.003)):
        ex.restore({"capital": ex.capital, "pos": {"BTC": {"size": u, "avg_px": 80000.0, "n_fills": 1}}})
    ctl.plans["BTC"] = MarketPlan(1, 240.0, 0.003, clock() - 10 * H)
    ctl.last_rebalance = clock()
    await step(ctl, clock, txf, hlf, s=5.0, n=12)                       # one minute: still cold, held
    assert not ctl.basis.warm("BTC") and ctl.plans["BTC"].dir == 1
    await step(ctl, clock, txf, hlf, s=5.0, n=60)                       # five more: warm, a flat basis reads its mean
    assert ctl.basis.warm("BTC") and ctl.plans["BTC"].dir == 0, ctl.why.get("BTC")
    assert "basis back at its mean" in ctl.why.get("BTC", "")


async def _urgent_on_one_sided(tmp_path, tx_capital, waited_s, **outage):
    clock = Clock()
    cfg = make_cfg(tmp_path, deleverage={"min_pct": 25.0, "max_pct": 25.0, "entry_headroom": 1.25},
                   **({"outage": outage} if outage else {}))
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    tx.restore({"capital": tx_capital, "pos": {"BTC": {"size": 0.08, "avg_px": 80000.0, "n_fills": 1}}})
    hl.restore({"capital": 1000.0, "pos": {"BTC": {"size": -0.08, "avg_px": 80000.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = 0.0385 if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if u else 0, u * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    _one_sided(hlf, "BTC", 80090.0)
    now = clock()
    ctl._one_sided_since["BTC"] = now - waited_s
    ctl.delever = {"t": now, "r": 0.48, "urgent": True, "cost0": 0.0, "usd0": 6400.0}
    txf.touch()
    hlf.touch()
    await ctl._trade(now)
    return [o for o in tx.live_orders("BTC") if o.tif == "ioc"]


async def test_rev2_2_pin_past_the_bound_a_primary_not_at_risk_waits_and_the_line_says_why(tmp_path, caplog):
    with caplog.at_level(logging.CRITICAL, logger="lbot.dn"):
        sent = await _urgent_on_one_sided(tmp_path, 3000.0, 61 * 60.0)
    assert not sent
    said = [r.getMessage() for r in caplog.records if "one-sided" in r.getMessage()]
    assert said and "not the leg at risk" in said[-1] and "T 25.0%" in said[-1], said


async def test_rev2_2_pin_with_no_bound_set_the_line_does_not_read_x_of_0_min(tmp_path, caplog):
    with caplog.at_level(logging.CRITICAL, logger="lbot.dn"):
        sent = await _urgent_on_one_sided(tmp_path, 1000.0, 600 * 60.0, flatten_after_min=0.0)
    assert not sent                                                  # 0 = never: the trim waits for the book
    said = [r.getMessage() for r in caplog.records if "one-sided" in r.getMessage()]
    assert said and "no bound set" in said[-1] and "of 0 min" not in said[-1], said
