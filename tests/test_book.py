from lbot.markets import Book, _to_int
from conftest import BTC


def test_to_int():
    assert _to_int("81722.5", 1) == 817225
    assert _to_int("0.00244", 5) == 244
    assert _to_int("2.4", 2) == 240
    assert _to_int(81722.5, 1) == 817225
    assert _to_int("0", 3) == 0


def msg(bids, asks, nonce, begin=None):
    d = {"bids": [{"price": p, "size": s} for p, s in bids], "asks": [{"price": p, "size": s} for p, s in asks],
         "nonce": nonce}
    if begin is not None:
        d["begin_nonce"] = begin
    return d


def test_snapshot_then_delta_and_remove():
    b = Book(BTC)
    b.snapshot(msg([("100.0", "1.0"), ("99.0", "2.0")], [("101.0", "1.0")], 10), 1.0)
    assert b.best_bid == 100.0 and b.best_ask == 101.0 and b.ready
    assert b.apply(msg([("100.0", "0.00000"), ("99.5", "1")], [], 12, begin=10), 2.0)
    assert b.best_bid == 99.5
    assert b.mid == 100.25
    assert abs(b.spread_bps - 1.5 / 100.25 * 1e4) < 1e-6


def test_gap_resets():
    b = Book(BTC)
    b.snapshot(msg([("100.0", "1")], [("101.0", "1")], 10), 1.0)
    assert not b.apply(msg([], [], 14, begin=11), 2.0)
    assert not b.ready


def test_crossed_and_depth():
    b = Book(BTC)
    b.snapshot(msg([("101.0", "1")], [("100.0", "1")], 1), 1.0)
    assert b.crossed
    b.snapshot(msg([("100.0", "1"), ("90.0", "5")], [("100.2", "2")], 1), 1.0)
    bid, ask = b.depth_usd(10.0)
    assert abs(bid - 100.0) < 1e-6 and abs(ask - 200.4) < 1e-6
