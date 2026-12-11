"""Independent review (reviewer E) of the 12 Dec audit-2 fixes in lbot/paper.py (paper2-1/2/4, kept skew) and
lbot/strategies/dn_report.py (clock-4, journal-1, journal-2).

Tests named *_GAP_* or *_BIAS_* FAIL on the reviewed code on purpose: each is evidence for a review finding. The
others pass and pin the neighbouring behaviour that the findings' severity depends on."""
import asyncio
import json

import pytest

from lbot.marketdata import Trade
from lbot.orders import Modify, Place, _mint
from lbot.paper import SKEW_WARMUP_S, PaperExchange
from lbot.strategies import dn_report as R
from conftest import set_book


def T(price, size, taker_buy, tid=1, ts_ms=0, acct=1):
    return Trade("BTC", tid, price, size, ts_ms, taker_buy, acct if taker_buy else 2, 2 if taker_buy else acct)


def ms(t):
    return int(round(t * 1000))


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


def submit(px, *ops):
    return asyncio.run(px.submit([_mint(op) for op in ops]))


def two_asks(feed, clock, at_50, nonce):
    """Our new price 80050 holds `at_50`; the old price 80060 holds 1.0."""
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, at_50), (80060.0, 1.0)], clock.t, nonce=nonce)


def warm(px, clock, lag, secs=SKEW_WARMUP_S + 20, step=5.0, tid=1000):
    for i in range(int(secs / step)):
        px.on_trades("BTC", [T(80001.0, 0.0002, True, tid=tid + i, ts_ms=ms(clock.t - lag), acct=9)])
        clock.advance(step)


def _resting_at_80060(px, clock, feed):
    two_asks(feed, clock, 0.5, 1)
    submit(px, Place("BTC", True, 80060.0, 0.001, 1))
    clock.advance(0.4)
    px.advance(clock.t)
    assert px.order(1).status == "open" and px.order(1).queue_ahead == pytest.approx(1.0)
    clock.advance(5.0)


# ------------------------------------------------------------------ paper2-1 for a Modify re-queue (not covered)

def test_reviewe_GAP_modify_requeue_book_first_trade_counted_twice_inside_the_trade_batch(px, clock, feed):
    """paper2-1's double count through a Modify (Lighter primary: modify_keeps_queue False, so a Modify re-queues
    at the back of the new price). The Modify lands at pm = t+0.3. At t+0.35 the book shows a 0.3 trade at the new
    price (0.5 -> 0.2). The trade message comes at t+0.4, its batch applies the Modify, the order opens on the
    post-trade level (0.2) and the same 0.3 trade takes the 0.2 and fills us. On the venue the order rested behind
    0.5 at t+0.3: 0.2 left ahead, no fill. No skew learnt yet (the first minute after every restart)."""
    _resting_at_80060(px, clock, feed)
    submit(px, Modify("BTC", 1, 80050.0, 0.001, True))
    clock.advance(0.35)
    two_asks(feed, clock, 0.2, 2)
    px.on_book("BTC")
    t_trade = clock.t
    clock.advance(0.05)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=5, ts_ms=ms(t_trade))])
    assert px.pos_units("BTC") == 0, "the book-first trade was counted twice after the Modify re-queued"


def test_reviewe_GAP_modify_requeue_book_first_trade_counted_twice_after_a_tick(px, clock, feed):
    """The same through the strategy's 0.25 s tick: the tick applies the Modify on the post-trade level, the trade
    message (stamped after the Modify landed, within the 1 s tolerance) then takes the queue again."""
    _resting_at_80060(px, clock, feed)
    submit(px, Modify("BTC", 1, 80050.0, 0.001, True))
    clock.advance(0.32)
    two_asks(feed, clock, 0.2, 2)
    px.on_book("BTC")
    t_trade = clock.t
    clock.advance(0.05)
    px.advance(clock.t)                                    # the strategy's tick
    assert px.order(1).price == 80050.0 and px.order(1).queue_ahead == pytest.approx(0.2)
    clock.advance(0.1)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=5, ts_ms=ms(t_trade))])
    assert px.pos_units("BTC") == 0, "the book-first trade was counted twice after the Modify re-queued"


def test_reviewe_modify_requeue_after_a_tick_is_protected_once_a_skew_is_learnt(px, clock, feed):
    """Passes: with a learnt skew and no tolerance, the re-queued order's active_at is the tick time, so a trade
    stamped before it is skipped. The gap above is therefore limited to the time before a skew is learnt (and to a
    trade batch that itself applies the Modify with the fastest delivery seen)."""
    warm(px, clock, 0.05)
    _resting_at_80060(px, clock, feed)
    submit(px, Modify("BTC", 1, 80050.0, 0.001, True))
    clock.advance(0.32)
    two_asks(feed, clock, 0.2, 2)
    px.on_book("BTC")
    t_trade = clock.t - 0.05
    clock.advance(0.05)
    px.advance(clock.t)
    clock.advance(0.1)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=5, ts_ms=ms(t_trade))])
    assert px.pos_units("BTC") == 0


# ------------------------------------------------------------------ a pending cut that no message ever takes

def test_reviewe_BIAS_trade_message_while_in_flight_leaves_a_stale_cut_that_blocks_the_first_real_fill(px, clock, feed):
    """The common ordering: book update then its trade message, both while the order is still in flight. The
    message is skipped (the order is pending) and does not take the cut it belongs to. The cut then absorbs the
    first real trade after the order rests. Venue (and the code before this change): rest behind 0.2, a 0.25 trade
    takes the 0.2 and fills our 0.001. Reviewed code: no fill. Stricter, but wrong, and this is the most common
    case of a trade at our price during the 0.3-0.4 s placement latency."""
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.5)], clock.t, nonce=1)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, 0.2)], clock.t, nonce=2)
    px.on_book("BTC")
    clock.advance(0.05)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=1, ts_ms=ms(clock.t - 0.1))])   # its message, order pending
    clock.advance(0.25)
    px.advance(clock.t)
    assert px.order(1).status == "open" and px.order(1).queue_ahead == pytest.approx(0.2)
    clock.advance(0.2)
    px.on_trades("BTC", [T(80050.0, 0.25, True, tid=2, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001), "a cut whose trade message already passed absorbed a real trade"


# ------------------------------------------------------------------ report: the weekly ledger under clock-3

DAY = 86400.0
MON = 1797206400.0           # Monday 14 Dec 2026 00:00 UTC
OLD = MON - 7 * DAY
T0 = MON - 2 * DAY


def _led(t, epoch, kind="ledger", **kw):
    r = {"t": t, "kind": kind, "epoch": epoch, "tx_fills": 0, "tx_volume": 0.0, "hl_fills": 0, "hl_volume": 0.0,
         "tx_fees": 0.0, "hl_fees": 0.0, "funding_tx": 0.0, "funding_hl": 0.0, "legging_cost": 0.0,
         "cost_usd": 0.0, "hours": 0.0, "avg_oi_usd": 0.0}
    r.update(kw)
    return r


def _fill(t, leg):
    return {"t": t, "kind": "fill", "leg": leg, "sym": "BTC", "px": 100000.0, "sz": 0.01, "fee": 0.0,
            "maker": leg == "txflow", "cid": int(t * 100), "pos": 0.0}


def test_reviewe_GAP_clock3_empty_duplicate_epoch_record_replaces_the_old_weeks_ledger(tmp_path):
    """clock-3 (open, in delta_neutral.py): a time-sync step back over Monday 00:00 journals the old week's `epoch`
    record a second time, EMPTY, and later than the full one. _week_ledgers keeps the newest record per epoch, so
    the old week's 5 fills and 48 h vanish from the '(ledger)' rows while the journal rows keep them. A ledger is
    cumulative within its week, so choosing per epoch the record with the most `hours` (newest on a tie) keeps
    the full one. The running bots cross Monday 14 Dec, and this laptop's clock is about 1.1 s off."""
    recs = [{"t": T0, "kind": "start", "resumed": False, "run_started": T0}]
    recs += [_fill(T0 + 60 * i, "txflow") for i in range(1, 6)]
    recs += [_led(T0 + 600, OLD, tx_fills=5, tx_volume=5000.0, hours=40.0),
             _led(MON + 0.5, OLD, kind="epoch", tx_fills=5, tx_volume=5000.0, hours=48.0),     # the real roll
             _led(MON - 0.6, MON, kind="epoch", hours=0.0003),                                # step back
             _led(MON + 1.0, OLD, kind="epoch", hours=0.0003),                                # empty duplicate
             _fill(MON + 600, "txflow"),
             _led(MON + 900, MON, tx_fills=1, tx_volume=1000.0, hours=0.25)]
    (tmp_path / "dn-20261212.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    a = R.analyse(R.load(tmp_path))
    assert a["tx_fills"] == 6
    assert a["ledger"]["tx_fills"] == 6, "the old week's ledger was replaced by clock-3's empty duplicate"
