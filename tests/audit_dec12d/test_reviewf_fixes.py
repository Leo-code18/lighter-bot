"""Neighbouring cases for the fixes made after review F of the 12 Dec audit 3 fixes: a trade the paper-3 check skips
uses up only the cuts recorded while the order travelled (papersim-6), and the `kill` / `exit` replies say when a
loss-halt flatten keeps running (console-1, console-5). Paper exchanges, fake clocks and tmp_path only."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from conftest import set_book                                    # noqa: E402
from dn_fixtures import Clock, build_pair, make_cfg, step        # noqa: E402
from lbot.dn_app import handle                                   # noqa: E402
from lbot.marketdata import Trade                                # noqa: E402
from lbot.orders import Cancel, Modify, Place, _mint             # noqa: E402
from lbot.paper import PaperExchange                             # noqa: E402
from test_console_cmds import hold, pin                          # noqa: E402
from test_super_console_fixes import _carried_halt               # noqa: E402

KILL_PLAIN = "paused: resting TxFlow orders are cancelled on the next tick; positions and hedging stay"


def run_now(coro):
    try:
        coro.send(None)
    except StopIteration as e:
        return e.value
    raise RuntimeError("submit awaited")


def submit(px, *ops):
    return run_now(px.submit([_mint(op) for op in ops]))


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


def sell(tid, size, ts_s):
    return Trade("BTC", tid, 80000.0, size, int(round(ts_s * 1000)), False, 20 + tid, 30 + tid)


def book(feed, clock, lvl, nonce):
    set_book(feed, "BTC", [(80000.0, lvl), (79999.0, 2.0)], [(80001.0, 1.0), (80002.0, 2.0)], clock.t, nonce=nonce)


# ------------------------------------------------------------------------------------------------ papersim-6
def test_skipped_trade_takes_its_flight_cut_but_never_the_cut_made_after_we_rested(px, feed, clock):
    """Both kinds at once: X's book update came while our buy travelled (a flight cut of 0.3), Y's after it rested
    (a cut of 0.4, queue 0.3). X's late message (0.5, executed 2 s before we rested) uses up its flight cut only, so
    Y's message uses up Y's cut and the queue stays 0.3, as on the venue. Then 0.3 empties the queue without a fill
    and the next sell fills us."""
    t0 = clock.t
    submit(px, Place("BTC", False, 80000.0, 0.001, 1, tif="post_only", tag="entry"))
    clock.advance(0.1)
    book(feed, clock, 0.7, 2)
    px.on_book("BTC")
    clock.advance(0.2)
    px.advance(clock.t)
    o = px.order(1)
    assert o.status == "open" and o.queue_ahead == pytest.approx(0.7) and px._rested_at[1] == clock.t
    clock.advance(0.1)
    book(feed, clock, 0.3, 3)
    px.on_book("BTC")
    t_y = clock.t
    assert o.queue_ahead == pytest.approx(0.3)
    clock.advance(0.1)
    px.on_trades("BTC", [sell(1, 0.5, o.active_at - 2.0)])           # X: skipped, flight cut only
    assert [(round(s, 9), p, at) for s, p, at in px._book_cut[1]] == [(0.4, 80000.0, t_y)]
    assert o.queue_ahead == pytest.approx(0.3) and not px.fills
    px.on_trades("BTC", [sell(2, 0.4, t0 + 0.35)])                   # Y's own message
    assert o.queue_ahead == pytest.approx(0.3) and 1 not in px._book_cut and not px.fills
    clock.advance(0.1)
    px.on_trades("BTC", [sell(3, 0.3, clock.t)])
    assert o.queue_ahead == pytest.approx(0.0) and not px.fills
    px.on_trades("BTC", [sell(4, 0.01, clock.t)])
    assert [f.size for f in px.fills] == [0.001]


def test_a_cut_made_after_we_rested_is_kept_for_a_later_trade_stricter_by_design(px, feed, clock):
    """The same messages as review F's case can come from X's own book update arriving late (after we rested): then
    the cut is X's, and the venue's queue would be 0.2 after Y. Paper cannot tell the two apart, and the fill model
    must never be looser than the venue, so the cut stays for the next trade: Y is swallowed, queue 0.6, no fill."""
    submit(px, Place("BTC", False, 80000.0, 0.001, 1, tif="post_only", tag="entry"))
    clock.advance(0.3)
    px.advance(clock.t)
    o = px.order(1)
    assert o.queue_ahead == pytest.approx(1.0)
    clock.advance(0.2)
    book(feed, clock, 0.6, 2)
    px.on_book("BTC")
    clock.advance(0.1)
    px.on_trades("BTC", [sell(1, 0.4, o.active_at - 2.0)])           # skipped: the cut is kept whole
    assert sum(c[0] for c in px._book_cut[1]) == pytest.approx(0.4) and o.queue_ahead == pytest.approx(0.6)
    px.on_trades("BTC", [sell(2, 0.4, clock.t)])
    assert o.queue_ahead == pytest.approx(0.6) and not px.fills


def test_rested_at_follows_the_order_and_goes_with_it(px, feed, clock):
    """Set when the order opens, moved when a Modify re-queues it, never set for a refused post-only order or an
    IOC, dropped when the cancel lands, on restore() and (backstop) by the on_book prune after a full fill."""
    submit(px, Place("BTC", False, 80000.0, 0.001, 1, tif="post_only", tag="entry"),
           Place("BTC", False, 80001.0, 0.001, 2, tif="post_only", tag="entry"),     # crosses: refused
           Place("BTC", False, 80002.0, 0.001, 3, tif="ioc", tag="hedge"))
    clock.advance(0.5)
    px.advance(clock.t)
    assert px._rested_at == {1: clock.t} and px.order(2) is None and px.order(3) is None
    submit(px, Modify("BTC", 1, 79999.0, 0.001, is_ask=False))
    clock.advance(0.3)
    px.advance(clock.t)
    assert px.order(1).price == 79999.0 and px._rested_at == {1: clock.t}
    submit(px, Cancel("BTC", 1))
    clock.advance(0.3)
    px.advance(clock.t)
    assert px.order(1) is None and not px._rested_at
    submit(px, Place("BTC", False, 80000.0, 0.001, 4, tif="post_only", tag="entry"))
    clock.advance(0.3)
    px.advance(clock.t)
    assert 4 in px._rested_at
    px.restore(px.snapshot())
    assert not px._rested_at
    submit(px, Place("BTC", False, 80000.0, 0.001, 5, tif="post_only", tag="entry"))
    clock.advance(0.3)
    px.advance(clock.t)
    px.on_trades("BTC", [sell(5, 1.5, clock.t)])                     # through the 1.0 ahead: filled
    assert px.order(5) is None and [f.size for f in px.fills][-1] == 0.001
    px.on_book("BTC")
    assert not px._rested_at


# ------------------------------------------------------------------------------------------------ console
async def _day_loss_halt(tmp_path, flatten_on=True):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    cfg["risk"]["flatten_on_loss_halt"] = flatten_on
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    ctl.pair_risk.loss_halt = "daily loss -60.00 <= -50.00"
    await step(ctl, clock, txf, hlf)
    return ctl, clock, txf, hlf


async def test_kill_during_a_same_day_loss_halt_says_the_flatten_keeps_running(tmp_path):
    ctl, clock, txf, hlf = await _day_loss_halt(tmp_path)
    out = await handle(SimpleNamespace(ctl=ctl), "kill")
    assert "daily-loss flatten keeps running" in out and "hedging stay" not in out
    await step(ctl, clock, txf, hlf)
    assert ctl.flattening                                          # and it does
    out = await handle(SimpleNamespace(ctl=ctl), "exit")
    assert "00:00 UTC" in out and "does not stop it" in out and "NOTHING exits yet" not in out


async def test_kill_and_exit_with_flatten_on_loss_halt_off_keep_their_old_replies(tmp_path):
    """No flatten runs under this halt, so `kill` keeps "positions and hedging stay" and `exit` keeps console-5's
    "NOTHING exits yet"."""
    ctl, *_ = await _day_loss_halt(tmp_path, flatten_on=False)
    assert not ctl.flattening
    assert "NOTHING exits yet" in await handle(SimpleNamespace(ctl=ctl), "exit")
    assert await handle(SimpleNamespace(ctl=ctl), "kill") == KILL_PLAIN


async def test_kill_during_a_carried_loss_halt_says_the_flatten_runs_until_resume(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    _carried_halt(ctl, clock)
    assert ctl.loss_flatten and not ctl.pair_risk.loss_halt
    out = await handle(SimpleNamespace(ctl=ctl), "kill")
    assert "loss-halt flatten keeps running" in out and "until `resume`" in out and "hedging stay" not in out


async def test_plain_kill_and_exit_replies_are_unchanged(tmp_path):
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    await step(ctl, clock, txf, hlf)
    assert (await handle(SimpleNamespace(ctl=ctl), "exit")).startswith("exit: maker orders take every market to flat")
    ctl.resume()
    assert await handle(SimpleNamespace(ctl=ctl), "kill") == KILL_PLAIN
    assert "NOTHING exits yet" in await handle(SimpleNamespace(ctl=ctl), "exit")
