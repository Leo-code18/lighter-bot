"""Fixes for reviewer E's findings on the 12 Dec audit-2 fixes (lbot/paper.py, lbot/strategies/dn_report.py): the
neighbouring cases that must keep working. The reviewer's own failing tests are in test_reviewe_paper_report.py."""
from __future__ import annotations

import asyncio
import json

import pytest

from lbot import dn
from lbot.marketdata import Trade
from lbot.orders import Cancel, CancelAll, Modify, Place, _mint
from lbot.paper import PaperExchange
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


def asks(feed, clock, at_50, at_60=1.0, nonce=1):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80050.0, at_50), (80060.0, at_60)], clock.t, nonce=nonce)


def resting_at(px, clock, feed, price, behind):
    """Our ask resting at `price` behind `behind` (the other level holds 1.0)."""
    asks(feed, clock, behind if price == 80050.0 else 0.5, behind if price == 80060.0 else 1.0, nonce=1)
    submit(px, Place("BTC", True, price, 0.001, 1))
    clock.advance(0.4)
    px.advance(clock.t)
    assert px.order(1).status == "open" and px.order(1).queue_ahead == pytest.approx(behind)
    clock.advance(5.0)


# ------------------------------------------------------------------ paper2-1 for a Modify re-queue

def test_modify_requeue_trade_message_in_flight_takes_its_cut_and_the_next_trade_fills(px, clock, feed):
    """The book shows a 0.3 trade at the new price and its message comes while the Modify is still on its way: the
    message takes the cut, so after the re-queue (behind 0.2) a 0.25 trade fills us, as on the venue."""
    resting_at(px, clock, feed, 80060.0, 1.0)
    submit(px, Modify("BTC", 1, 80050.0, 0.001, True))
    clock.advance(0.1)
    asks(feed, clock, 0.2, nonce=2)
    px.on_book("BTC")
    clock.advance(0.05)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=5, ts_ms=ms(clock.t - 0.05))])
    assert px.pos_units("BTC") == 0 and px.order(1).price == 80060.0
    clock.advance(0.2)
    px.advance(clock.t)
    assert px.order(1).price == 80050.0 and px.order(1).queue_ahead == pytest.approx(0.2)
    assert 1 not in px._book_cut
    clock.advance(0.2)
    px.on_trades("BTC", [T(80050.0, 0.25, True, tid=6, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_modify_requeue_with_no_book_change_queues_on_the_level_and_fills_normally(px, clock, feed):
    resting_at(px, clock, feed, 80060.0, 1.0)
    submit(px, Modify("BTC", 1, 80050.0, 0.001, True))
    clock.advance(0.35)
    px.advance(clock.t)
    assert px.order(1).queue_ahead == pytest.approx(0.5) and 1 not in px._book_cut
    assert not px._seen_mod and not px._mod_cut
    clock.advance(0.1)
    px.on_trades("BTC", [T(80050.0, 0.6, True, tid=5, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_size_only_modify_keeps_a_cut_made_before_it_for_the_trade_message_behind_it(px, clock, feed):
    """Same price (size change), Lighter re-queues at the back. A 0.3 drop the book showed before the Modify was a
    cut on the resting order; its trade message arrives after the re-queue and must not take the new queue."""
    resting_at(px, clock, feed, 80050.0, 0.5)
    asks(feed, clock, 0.2, nonce=2)
    px.on_book("BTC")
    t_trade = clock.t
    clock.advance(0.05)
    submit(px, Modify("BTC", 1, 80050.0, 0.002, True))
    clock.advance(0.35)
    px.advance(clock.t)
    assert px.order(1).size == 0.002 and px.order(1).queue_ahead == pytest.approx(0.2)
    clock.advance(0.05)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=5, ts_ms=ms(t_trade))])
    assert px.pos_units("BTC") == 0
    clock.advance(0.1)
    px.on_trades("BTC", [T(80050.0, 0.25, True, tid=6, ts_ms=ms(clock.t))])   # takes 0.2, fills 0.002
    assert px.pos_units("BTC") == pytest.approx(-0.002)


def test_modify_keeps_queue_exchange_ignores_the_requeue_cuts(feed, clock):
    """TxFlow (modify_keeps_queue): the amended order keeps its place, so the re-queue cuts are not used."""
    px = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4,
                       modify_keeps_queue=True)
    resting_at(px, clock, feed, 80060.0, 1.0)
    submit(px, Modify("BTC", 1, 80050.0, 0.001, True))
    clock.advance(0.1)
    asks(feed, clock, 0.2, nonce=2)
    px.on_book("BTC")
    assert px._mod_cut
    clock.advance(0.25)
    px.advance(clock.t)
    assert px.order(1).price == 80050.0 and px.order(1).queue_ahead == pytest.approx(0.1)   # half the level
    assert not px._mod_cut and not px._seen_mod and 1 not in px._book_cut


def test_cancel_and_fill_drop_the_pending_modify_state(px, clock, feed):
    resting_at(px, clock, feed, 80060.0, 1.0)
    submit(px, Modify("BTC", 1, 80050.0, 0.001, True))
    asks(feed, clock, 0.2, nonce=2)
    px.on_book("BTC")
    assert 1 in px._seen_mod and 1 in px._mod_cut
    submit(px, Cancel("BTC", 1))
    assert not px._seen_mod and not px._mod_cut and not px._pending_mod
    clock.advance(1.0)
    px.advance(clock.t)
    assert px.order(1) is None


def test_cancel_all_for_every_market_drops_the_pending_modify_state(px, clock, feed):
    resting_at(px, clock, feed, 80060.0, 1.0)
    submit(px, Modify("BTC", 1, 80050.0, 0.001, True))
    submit(px, CancelAll(None))
    assert not px._seen_mod and not px._mod_cut and not px._pending_mod


# ------------------------------------------------------------------ a trade message while the order is in flight

def test_in_flight_trade_at_another_price_leaves_the_cut_alone(px, clock, feed):
    """Only a trade at our price on the side that hits us takes a cut while the order is on its way."""
    asks(feed, clock, 0.5)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    asks(feed, clock, 0.2, nonce=2)
    px.on_book("BTC")
    clock.advance(0.05)
    px.on_trades("BTC", [T(80060.0, 0.3, True, tid=1, ts_ms=ms(clock.t)),        # another price
                         T(80050.0, 0.3, False, tid=2, ts_ms=ms(clock.t))])      # a seller: does not hit our ask
    assert sum(c[0] for c in px._book_cut[1]) == pytest.approx(0.3)


def test_in_flight_trade_takes_at_most_the_cut(px, clock, feed):
    """A 0.5 trade message against a 0.3 cut: the cut is used up, nothing else is touched, the order opens behind
    the level the book shows and is not filled by the message."""
    asks(feed, clock, 0.5)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    asks(feed, clock, 0.2, nonce=2)
    px.on_book("BTC")
    clock.advance(0.05)
    px.on_trades("BTC", [T(80050.0, 0.5, True, tid=1, ts_ms=ms(clock.t))])
    assert 1 not in px._book_cut and px.pos_units("BTC") == 0
    clock.advance(0.2)
    px.advance(clock.t)
    assert px.order(1).queue_ahead == pytest.approx(0.2)


# ------------------------------------------------------------------ an order cancelled before it opened

def test_cancelled_on_its_way_queues_behind_the_level_until_the_cancel_lands(px, clock, feed):
    """The engineer's open issue: an ask behind 5.0 cancelled 0.1 s after submit was filled by a 0.01 trade with
    queue 0. Now it rests behind 5.0 from active_at to cancel_at, as on the venue."""
    asks(feed, clock, 5.0)
    submit(px, Place("BTC", True, 80050.0, 0.001, 1))
    clock.advance(0.1)
    submit(px, Cancel("BTC", 1))
    clock.advance(0.25)                                   # after active_at (0.3), before cancel_at (0.4)
    px.on_trades("BTC", [T(80050.0, 0.01, True, tid=1, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == 0
    o = px.order(1)
    assert o.status == "cancelling" and o.queue_ahead == pytest.approx(4.99)
    clock.advance(0.1)
    px.advance(clock.t)
    assert px.order(1) is None and not px._unopened


def test_cancelled_on_its_way_with_nothing_ahead_can_still_fill_before_the_cancel_lands(px, clock, feed):
    """The venue's adverse selection: the order reached the book before its cancel did, with nobody ahead."""
    asks(feed, clock, 0.5)
    submit(px, Place("BTC", True, 80055.0, 0.001, 1))     # a new price: nothing queued there
    clock.advance(0.1)
    submit(px, Cancel("BTC", 1))
    clock.advance(0.25)
    px.on_trades("BTC", [T(80055.0, 0.01, True, tid=1, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_cancelled_on_its_way_and_crossing_is_refused_as_post_only(px, clock, feed):
    asks(feed, clock, 0.5)
    events = []
    px.on_order_event = lambda ev, o, why: events.append(ev)
    submit(px, Place("BTC", True, 80000.0, 0.001, 1))     # at the best bid: would cross
    clock.advance(0.1)
    submit(px, Cancel("BTC", 1))
    clock.advance(0.25)
    px.on_trades("BTC", [T(80000.0, 0.01, True, tid=1, ts_ms=ms(clock.t))])
    assert px.order(1) is None and px.post_only_rejects == 1 and events == ["rejected"]
    assert px.pos_units("BTC") == 0


def test_cancel_that_lands_first_means_the_order_never_rests(feed, clock):
    """Cancel latency shorter than placement: the cancel lands before the order would rest; it never trades."""
    px = PaperExchange(feed, feed.specs, 500.0, 0.3, 0.1, 0.0, clock=clock, latency_taker_s=0.4)
    asks(feed, clock, 0.5)
    submit(px, Place("BTC", True, 80055.0, 0.001, 1))     # nothing queued at 80055
    clock.advance(0.1)
    submit(px, Cancel("BTC", 1))
    clock.advance(0.25)
    px.on_trades("BTC", [T(80055.0, 0.01, True, tid=1, ts_ms=ms(clock.t))])
    assert px.order(1) is None and px.pos_units("BTC") == 0 and not px._unopened


def test_cancelled_resting_order_is_unchanged(px, clock, feed):
    """An order that had opened and is then cancelled keeps today's behaviour: it trades on its queue until the
    cancel lands, and sends no second 'open' event."""
    events = []
    px.on_order_event = lambda ev, o, why: events.append(ev)
    resting_at(px, clock, feed, 80050.0, 0.5)
    submit(px, Cancel("BTC", 1))
    assert not px._unopened
    clock.advance(0.1)
    px.on_trades("BTC", [T(80050.0, 0.6, True, tid=1, ts_ms=ms(clock.t))])
    assert px.pos_units("BTC") == pytest.approx(-0.001) and events == ["open"]


# ------------------------------------------------------------------ report

DAY = 86400.0
MON = 1797206400.0
OLD = MON - 7 * DAY
T0 = MON - 2 * DAY


def _start(t, resumed=False, run_started=None, marked=True):
    r = {"t": t, "kind": "start", "mode": "paper"}
    if marked:
        r.update(resumed=resumed, run_started=run_started or t)
    return r


def _fill(t, leg="txflow"):
    return {"t": t, "kind": "fill", "leg": leg, "sym": "BTC", "px": 100000.0, "sz": 0.01, "fee": 0.0,
            "maker": leg == "txflow", "cid": int(t * 100), "pos": 0.0}


def _led(t, epoch, kind="ledger", **kw):
    r = {"t": t, "kind": kind, "epoch": epoch, "tx_fills": 0, "tx_volume": 0.0, "hl_fills": 0, "hl_volume": 0.0,
         "tx_fees": 0.0, "hl_fees": 0.0, "funding_tx": 0.0, "funding_hl": 0.0, "legging_cost": 0.0,
         "cost_usd": 0.0, "hours": 1.0, "avg_oi_usd": 0.0}
    r.update(kw)
    return r


def _write(folder, recs):
    (folder / "dn-1.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")


def test_week_ledger_newest_wins_on_equal_hours_and_more_hours_win_otherwise():
    run = [_start(T0), _led(T0 + 300, OLD, tx_fills=1, hours=0.5), _led(T0 + 600, OLD, tx_fills=2, hours=0.5),
           _led(T0 + 900, OLD, tx_fills=3, hours=0.75)]
    assert R._week_ledgers(run)[0]["tx_fills"] == 3
    assert R._week_ledgers(run[:3])[0]["tx_fills"] == 2


def test_run_picks_an_earlier_run_and_a_bad_index_is_refused(tmp_path, capsys):
    a_t, b_t = T0 - 8 * DAY, T0
    recs = [_start(a_t), _fill(a_t + 60), _fill(a_t + 120), _led(a_t + 300, OLD - 7 * DAY, tx_fills=2),
            _start(b_t), _fill(b_t + 60), _led(b_t + 300, OLD, tx_fills=1)]
    assert R.analyse(recs)["tx_fills"] == 1
    assert R.analyse(recs, run=0)["tx_fills"] == 2 == R.analyse(recs, run=-2)["tx_fills"]
    with pytest.raises(ValueError):
        R.analyse(recs, run=2)
    _write(tmp_path, recs)
    assert dn.main(["report", str(tmp_path), "--run", "0"]) == 0
    out = capsys.readouterr().out
    assert "run 0 of the 2 in the folder, not the newest" in out and "| tx_fills | 2 |" in out
    assert "Runs in this folder" in out and "0: fresh" in out and "1: fresh" in out
    assert dn.main(["report", str(tmp_path), "--run", "5"]) == 1
    assert "no run 5" in capsys.readouterr().out


def test_unmarked_block_hours_leave_out_the_downtime_between_its_processes(tmp_path, capsys):
    """Two old processes 5 days apart with no run marker, then a fresh run in the same calendar week: --all counts
    each process's own span, and the tag says the four rows are run-weeks over fewer calendar weeks."""
    p1, p2 = OLD + 3600, OLD + 5 * DAY
    recs = [_start(p1, marked=False), _fill(p1 + 60), _led(p1 + 3600, OLD, tx_fills=1, hours=1.0),
            _start(p2, marked=False), _fill(p2 + 60), _led(p2 + 7200, OLD, tx_fills=2, hours=3.0),
            _start(T0), _fill(T0 + 60), _led(T0 + 1800, OLD, tx_fills=1, hours=0.5)]
    a = R.analyse(recs, all_runs=True)
    assert a["hours"] == pytest.approx(1.0 + 2.0 + 0.5)
    assert R.analyse(recs, run=0)["hours"] == pytest.approx(3.0)
    assert R.analyse(recs)["hours"] == pytest.approx(0.5)              # the marked run: unchanged
    _write(tmp_path, recs)
    assert R.report_cli(str(tmp_path), all_runs=True) == 0
    out = capsys.readouterr().out
    assert "each process's own span" in out and "2 run-weeks over 1 calendar week added up" in out
    assert R.report_cli(str(tmp_path), run=0) == 0
    assert "the records before the first fresh-start record" in capsys.readouterr().out
