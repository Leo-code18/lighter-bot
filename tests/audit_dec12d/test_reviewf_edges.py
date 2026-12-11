"""Review F of the 12 Dec audit 3 fixes: edges the engineers' own tests do not reach. Paper exchanges, fake clocks
and tmp_path only: nothing is started, nothing goes on the network."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from conftest import set_book                                    # noqa: E402
from dn_fixtures import Clock, build_pair, make_cfg, step        # noqa: E402
from lbot import awake                                           # noqa: E402
from lbot.dn_app import DnApp, handle, paper_resume_check        # noqa: E402
from lbot.marketdata import Trade                                # noqa: E402
from lbot.orders import Cancel, CancelAll, Modify, Place, _mint  # noqa: E402
from lbot.paper import PaperExchange                             # noqa: E402
from test_console_cmds import hold, pin                          # noqa: E402
from test_super_edges import resume_cfg                          # noqa: E402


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


# ------------------------------------------------------------------------------------------------ super-1
class SilentFeed:
    def __init__(self):
        self.stopped = False

    async def run(self):
        await asyncio.sleep(3600)

    async def wait_ready(self, timeout):
        return False

    def stop(self):
        self.stopped = True


def test_reviewf_super1_books_late_with_a_real_controller_keeps_the_saved_run(tmp_path, monkeypatch):
    """The engineers' super-1 test stubs build() and has no controller, so shutdown() skipped cancel_all, drain and
    save_state. Here a real paper controller (paper.resume, a hedged position, a run with an end) meets late books:
    exit 1, promptly, and the state file it leaves still holds the accounts and the run, and still resumes."""
    cfg = resume_cfg(tmp_path)
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    run0 = {"started": clock() - 3600.0, "deadline": clock() + 100 * 3600.0, "hours": 101.0}
    ctl.run_info = dict(run0)
    ctl.save_state()
    for b in list(txf.books.values()) + list(hlf.books.values()):
        b.reset()                                                 # the books are not there (a reconnect)

    async def build(self):
        self.ctl = ctl
        self.tx_feed, self.hl_feed = SilentFeed(), SilentFeed()

    monkeypatch.setattr(DnApp, "build", build)
    monkeypatch.setattr(awake, "hold", lambda: None)
    monkeypatch.setattr(awake, "release", lambda: None)
    app = DnApp(cfg, "paper", False)

    async def main():
        await asyncio.wait_for(app.run(1.0), 20.0)               # no hang on the new path

    asyncio.run(main())
    assert app.exit_code == 1
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    assert d["run"] == run0
    legs = d["paper"]["legs"]
    sizes = sorted(round(float(p["size"]), 9) for leg in legs.values() for p in leg["account"]["pos"].values())
    assert sizes == [-0.01, 0.01]
    assert paper_resume_check(ctl.state_path, cfg, clock() + 60.0) is None
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert again.resumed and again.tx.exchange.pos_units("BTC") == pytest.approx(0.01)
    assert again.hl.exchange.pos_units("BTC") == pytest.approx(-0.01)


# ------------------------------------------------------------------------------------------------ papersim-2
def test_reviewf_papersim2_ioc_sent_before_a_late_cancel_executes_once_even_if_advance_comes_late(px, clock):
    """The IOC arrives at t+0.4; the Cancel is sent at t+0.2 (lands t+0.5). Paper is advanced only at t+2.0, after
    both: the IOC executes once (it reached the venue first), and later advances and a CancelAll do nothing more."""
    submit(px, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc", tag="hedge"))
    clock.advance(0.2)
    submit(px, Cancel("BTC", 1))
    clock.advance(1.8)
    px.advance(clock.t)
    assert [f.size for f in px.fills] == [0.001] and px.order(1) is None
    submit(px, CancelAll(None))
    clock.advance(2.0)
    px.advance(clock.t)
    px.on_trades("BTC", [Trade("BTC", 9, 80000.0, 5.0, 0, False, 7, 11)])
    assert [f.size for f in px.fills] == [0.001] and px.pos_units("BTC") == pytest.approx(0.001)


def test_reviewf_papersim2_ioc_whose_cancel_lands_first_never_executes_even_if_advance_comes_late(feed, clock):
    """Cancel latency shorter than the taker's (0.1 s against 0.4 s, sent in the same request): the cancel lands
    first, so the IOC is dropped however late paper is advanced, and it never fills as a maker either."""
    p = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.1, 0.0, clock=clock, latency_taker_s=0.4)
    submit(p, Place("BTC", False, 80002.0, 0.001, 1, tif="ioc", tag="hedge"), Cancel("BTC", 1))
    clock.advance(2.0)
    p.on_trades("BTC", [Trade("BTC", 9, 79990.0, 5.0, 0, False, 7, 11)])
    p.advance(clock.t)
    assert not p.fills and p.order(1) is None


# ------------------------------------------------------------------------------------------------ papersim-5
def test_reviewf_papersim5_modify_landing_while_the_book_resyncs_stays_unmeasured(feed, clock):
    """Lighter (modify re-queues): an order rests, the book resets, a Modify to 80000 lands during the gap. It must
    stay unmeasured, and once the snapshot shows 1.0 at 80000 a sell of 0.5 there must not fill it."""
    p = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)
    submit(p, Place("BTC", False, 79999.0, 0.001, 1, tif="post_only", tag="entry"))
    clock.advance(0.5)
    p.advance(clock.t)
    assert p.order(1).status == "open"
    feed.books["BTC"].reset()
    submit(p, Modify("BTC", 1, 80000.0, 0.001, is_ask=False))
    clock.advance(0.5)
    p.advance(clock.t)
    assert 1 in p._unmeasured
    set_book(feed, "BTC", [(80000.0, 1.0), (79999.0, 2.0)], [(80001.0, 1.0), (80002.0, 2.0)], clock.t, nonce=9)
    p.on_book("BTC")
    assert p.order(1).queue_ahead == pytest.approx(1.0) and 1 not in p._unmeasured
    clock.advance(0.5)
    p.on_trades("BTC", [Trade("BTC", 10, 80000.0, 0.5, 0, False, 7, 11)])
    assert not p.fills


# ------------------------------------------------------------------------------------------------ papersim-6
def test_reviewf_papersim6_a_late_pre_send_trade_never_takes_the_cut_of_a_trade_after_we_rested(px, feed, clock):
    """papersim-6 lets a trade the paper-3 check skips use up the order's book cut, on the premise that the cut is
    that trade's own (its book update seen while the order travelled). A cut recorded AFTER the order rested belongs
    to a later trade Y. Here X executed and showed in the book before we sent (it is already in the queue we were
    measured on), and its trade message comes late, after Y's book update but before Y's message. X takes Y's cut,
    so Y's message shortens the queue a second time: paper's queue is 0.2 where the venue's is 0.6, and a sell of 0.3
    fills us where the venue would not. Looser than the exchange, which the fill model must never be."""
    t0 = clock.t
    submit(px, Place("BTC", False, 80000.0, 0.001, 1, tif="post_only", tag="entry"))
    clock.advance(0.5)
    px.advance(clock.t)
    o = px.order(1)
    assert o.status == "open" and o.queue_ahead == pytest.approx(1.0)
    # Y (after we rested): its book update first: 80000 shows 0.6, a cut of 0.4 for Y's message to come
    set_book(feed, "BTC", [(80000.0, 0.6), (79999.0, 2.0)], [(80001.0, 1.0), (80002.0, 2.0)], clock.t, nonce=2)
    px.on_book("BTC")
    assert o.queue_ahead == pytest.approx(0.6)
    clock.advance(0.1)
    # X's late message: executed 2 s before we rested (skipped by paper-3), its book update came before our send
    px.on_trades("BTC", [Trade("BTC", 1, 80000.0, 0.4, int(round((o.active_at - 2.0) * 1000)), False, 21, 31)])
    # Y's own message
    px.on_trades("BTC", [Trade("BTC", 2, 80000.0, 0.4, int(round((t0 + 0.5) * 1000)), False, 22, 32)])
    assert o.queue_ahead == pytest.approx(0.6), f"queue {o.queue_ahead}: Y was counted twice"
    clock.advance(0.1)
    px.on_trades("BTC", [Trade("BTC", 3, 80000.0, 0.3, int(round(clock.t * 1000)), False, 23, 33)])
    assert not px.fills, "a sell of 0.3 behind 0.6 of real queue filled us"


# ------------------------------------------------------------------------------------------------ console-5
async def test_reviewf_console5_exit_during_a_same_day_loss_halt_does_not_say_nothing_exits(tmp_path):
    """A same-day loss halt with risk.flatten_on_loss_halt (the default) flattens with reduce-only IOCs whatever
    the console says (`flattening` reads loss_halt). The new `exit` reply checks urgent_flatten, loss_flatten and
    pause+flatten but not this, so it answers "NOTHING exits yet ... `resume` clears this exit too" while the legs
    are being flattened, and `resume` does not stop that flatten (the daily-loss halt stays until 00:00 UTC)."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    ctl.pair_risk.loss_halt = "daily loss -60.00 <= -50.00"
    await step(ctl, clock, txf, hlf)
    assert ctl.flattening                                         # the flatten runs
    out = await handle(SimpleNamespace(ctl=ctl), "exit")
    assert "NOTHING exits yet" not in out, out
