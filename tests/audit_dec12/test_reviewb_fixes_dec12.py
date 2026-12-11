"""Fixes for review B of the 12 Dec audit fixes: the neighbouring cases that must keep working. The review's own
tests are in test_reviewb_dec12.py. Paper only; no network, no shortcut is written."""
import asyncio
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from conftest import set_book
from lbot import config as core
from lbot.dn_app import DnApp
from lbot.marketdata import Trade
from lbot.orders import Place, _mint
from lbot.paper import SKEW_WARMUP_S, SKEW_WINDOW_S, TRADE_TS_TOL_S, PaperExchange
from lbot.strategies import dn_config as dncfg

ROOT = Path(__file__).resolve().parents[2]


def T(price, size, taker_buy, tid=1, ts_ms=0, acct=1):
    return Trade("BTC", tid, price, size, ts_ms, taker_buy, acct if taker_buy else 2, 2 if taker_buy else acct)


def ms(t):
    return int(t * 1000)


@pytest.fixture
def px(feed, clock):
    return PaperExchange(feed, feed.specs, 500.0, 0.3, 0.3, 0.0, clock=clock, latency_taker_s=0.4)


def place(px, clock, is_ask, price, size, cid=1, wait=0.4):
    asyncio.run(px.submit([_mint(Place("BTC", is_ask, price, size, cid))]))
    clock.advance(wait)
    px.advance(clock.t)


# ---------------------------------------------------------------- paper-1: a taker's sweep in any listed order

def test_paper1_review_a_bid_sweep_listed_newest_first_gives_the_queue_its_share(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0), (79950.0, 0.3)], [(80001.0, 1.0)], clock.t)
    place(px, clock, False, 79950.0, 0.5)
    assert px.order(1).queue_ahead == pytest.approx(0.3)
    px.on_trades("BTC", [T(79940.0, 0.4, False, tid=3), T(79950.0, 0.3, False, tid=2)])
    assert px.pos_units("BTC") == pytest.approx(0.4)


def test_paper1_review_the_chronological_sweep_is_unchanged(px, clock, feed):
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80001.0, 1.0), (80050.0, 0.3)], clock.t)
    place(px, clock, True, 80050.0, 0.5)
    px.on_trades("BTC", [T(80050.0, 0.3, True, tid=2), T(80060.0, 0.4, True, tid=3)])
    assert px.pos_units("BTC") == pytest.approx(-0.4)


def test_paper1_review_two_takers_are_not_merged_by_the_reorder(px, clock, feed):
    """Different takers: the through trade of taker 6 is its own order (reach 0.4), the at-price trade of taker 5
    only feeds the queue; 0.4 fills whichever way they are listed."""
    set_book(feed, "BTC", [(80000.0, 1.0)], [(80001.0, 1.0), (80050.0, 0.3)], clock.t)
    place(px, clock, True, 80050.0, 0.5)
    px.on_trades("BTC", [T(80060.0, 0.4, True, tid=3, acct=6), T(80050.0, 0.3, True, tid=2, acct=5)])
    assert px.pos_units("BTC") == pytest.approx(-0.4)


# ---------------------------------------------------------------- paper-3: the clock skew estimated from trades

def warm(px, clock, lag, seconds=SKEW_WARMUP_S + 10, step=5.0, tid=100):
    """Trades on the bid side, far from any order of ours, delivered `lag` s after their venue stamp."""
    t = 0.0
    while t < seconds:
        clock.advance(step)
        t += step
        tid += 1
        px.on_trades("BTC", [T(79000.0, 0.001, False, tid=tid, ts_ms=ms(clock.t - lag))])
    return tid


def test_paper3_review_a_skew_seen_before_the_order_lets_the_hit_trade_fill(px, clock):
    warm(px, clock, 1.55)                                   # laptop 1.5 s ahead, 50 ms delivery
    place(px, clock, True, 80050.0, 0.001)
    act = px.order(1).active_at
    clock.advance(0.3)
    px.on_trades("BTC", [T(80060.0, 0.002, True, tid=2, ts_ms=ms(act - 1.5 + 0.1))])
    assert px.pos_units("BTC") == pytest.approx(-0.001)


def test_paper3_review_with_no_skew_a_late_message_is_still_skipped(px, clock):
    warm(px, clock, 0.1)
    t0 = clock.t
    place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(t0 - 1.0))])
    assert px.pos_units("BTC") == 0


def test_paper3_review_a_burst_of_late_messages_does_not_raise_the_estimate(px, clock):
    tid = warm(px, clock, 0.1)
    warm(px, clock, 5.0, seconds=20, step=1.0, tid=tid)     # a stall: 20 s of trades delivered 5 s late
    assert px._skew(clock.t) == pytest.approx(0.1)
    t0 = clock.t
    place(px, clock, True, 80050.0, 0.001)
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(t0 - 1.0))])
    assert px.pos_units("BTC") == 0


def test_paper3_review_no_correction_before_the_warm_up(px, clock):
    warm(px, clock, 1.55, seconds=SKEW_WARMUP_S / 2)
    assert px._skew(clock.t) == 0.0


def test_paper3_review_the_estimate_expires_after_a_quiet_window(px, clock):
    warm(px, clock, 1.55)
    assert px._skew(clock.t) == pytest.approx(1.55)
    clock.advance(SKEW_WINDOW_S + 1)
    assert px._skew(clock.t) == 0.0
    warm(px, clock, 1.55, seconds=10)                       # a new warm-up starts
    assert px._skew(clock.t) == 0.0


def test_paper3_review_a_laptop_clock_behind_the_venue_is_corrected_too(px, clock):
    """Laptop 3 s behind: a trade stamped 1.5 s (venue clock) after our active_at executed 1.5 s BEFORE the order
    rested. The bare check let it fill; the correction skips it (stricter)."""
    warm(px, clock, -2.95)
    place(px, clock, True, 80050.0, 0.001)
    act = px.order(1).active_at
    px.on_trades("BTC", [T(80060.0, 1.0, True, tid=2, ts_ms=ms(act + 1.5))])
    assert px.pos_units("BTC") == 0


def test_paper3_review_a_large_skew_is_logged_once(px, clock, caplog):
    with caplog.at_level(logging.WARNING, logger="lbot.paper"):
        warm(px, clock, 1.55)
        warm(px, clock, 1.55, seconds=20)
    assert sum("clock" in r.getMessage() for r in caplog.records) == 1
    assert TRADE_TS_TOL_S < 1.55


# ---------------------------------------------------------------- funding-2: a message count, not id()

def _app(stale_s=10.0):
    a = DnApp.__new__(DnApp)
    a.cfg = {"dn": {"funding": {"stale_s": stale_s}}}
    a._stats_seen = {}
    return a


def test_funding2_review_the_count_keeps_a_live_feed_fresh_even_when_id_repeats():
    a, st = _app(), {"current_funding_rate": "0.001"}     # one dict object: id() never changes
    for i in range(30):
        assert a._stats_fresh("tx", "BTC", st, 100.0 + 20.0 * i, n=i + 1)


def test_funding2_review_an_unchanged_count_goes_stale_after_stale_s():
    a, st = _app(), {"current_funding_rate": "0.001"}
    assert a._stats_fresh("tx", "BTC", st, 100.0, n=7)
    assert a._stats_fresh("tx", "BTC", {"current_funding_rate": "0.001"}, 105.0, n=7)   # a new dict, same count
    assert not a._stats_fresh("tx", "BTC", st, 111.0, n=7)


def test_funding2_review_a_feed_without_the_count_keeps_the_id_guard():
    a, st = _app(), {"current_funding_rate": "0.001"}
    assert a._stats_fresh("hedge", "BTC", st, 100.0)
    assert a._stats_fresh("hedge", "BTC", st, 105.0)
    assert not a._stats_fresh("hedge", "BTC", st, 111.0)


def test_funding2_review_the_lighter_feed_counts_market_stats_messages(feed):
    mid = feed.specs["BTC"].market_id
    for i in range(5):
        feed.handle({"type": "update/market_stats",
                     "market_stats": {"market_id": mid, "current_funding_rate": f"0.00{i}"}})
    assert feed.stats_n == {"BTC": 5}
    assert feed.stats["BTC"]["current_funding_rate"] == "0.004"
    feed.handle({"type": "update/market_stats", "market_stats": {"market_id": 99999}})    # unknown market
    assert feed.stats_n == {"BTC": 5}


# ---------------------------------------------------------------- config-1: paper variants' risk overrides

def _mm(tmp_path, variants):
    u = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8")) or {}
    u.setdefault("paper", {})["variants"] = variants
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(u), encoding="utf-8")
    return core.load_config(p, root=tmp_path)


@pytest.mark.parametrize("key,value", [("daily_loss_usd", float("inf")), ("max_order_usd", float("nan")),
                                       ("max_gross_usd", float("inf")), ("leverage_cap", None),
                                       ("max_order_usd", 0), ("daily_loss_usd", -1)])
def test_config1_review_a_variant_cannot_switch_a_limit_off(tmp_path, key, value):
    with pytest.raises(core.ConfigError, match=f"variant v1.*{key}"):
        _mm(tmp_path, [{"name": "v1", "risk": {key: value}}])


def test_config1_review_finite_variant_overrides_and_plain_variants_still_load(tmp_path):
    cfg = _mm(tmp_path, [{"name": "v1", "risk": {"daily_loss_usd": 5.0, "max_order_usd": 50}},
                         {"name": "w3", "quote": {"half_spread_bps": 3.0}}])
    assert core.risk_params(cfg, cfg["paper"]["variants"][0])["daily_loss_usd"] == 5.0


# ---------------------------------------------------------------- config-3: shortcut name = channel

@pytest.mark.parametrize("path", ["config.dn-lighter-hedge.yaml", "paper-runs/configs/config.dn-xmr.yaml",
                                  "x.yaml", "config.dn-lighter-hedge.example.yaml", "config.dn.yaml"])
def test_config3_review_the_shortcut_is_named_by_the_channel(monkeypatch, path):
    sys.path.insert(0, str(ROOT / "tools"))
    import make_dn_shortcuts as mds
    made = []
    monkeypatch.setattr(mds, "make", lambda name, args: made.append((name, args)) or name)
    monkeypatch.setattr(sys, "argv", ["make_dn_shortcuts.py", "--paper-config", path])
    assert mds.main() == 0
    assert [n for n, _ in made] == [dncfg.channel("paper", {"_path": path})]
    if path.endswith("config.dn-lighter-hedge.yaml"):
        assert made[0][0] == "dn-paper-lighter-hedge"         # the usual name: as before


# ---------------------------------------------------------------- tools-2: an empty side is an unfillable sample

def _scan(monkeypatch, capsys, rh_book):
    sys.path.insert(0, str(ROOT / "tools"))
    import dn_market_scan as scan
    import lbot.envs
    import lbot.marketdata
    deep = {"bids": [{"price": "99.99", "remaining_base_amount": "100"}],
            "asks": [{"price": "100.01", "remaining_base_amount": "100"}]}
    calls = {}

    class FakeRest:
        def __init__(self, url):
            self.env = url

        async def __aenter__(self):
            return self

        async def close(self):
            pass

        async def get(self, path, params=None):
            if path == "/api/v1/orderBookDetails":
                return {"order_book_details": [{"symbol": "AAA", "market_id": 1, "size_decimals": 2,
                                                "market_type": "perp"}]}
            if path == "/api/v1/orderBookOrders":
                n = calls[self.env] = calls.get(self.env, 0) + 1
                return rh_book(n) if self.env == "rh" else deep
            if path == "/api/v1/recentTrades":
                return {"trades": [{"timestamp": 1000, "usd_amount": "10"}, {"timestamp": 2000, "usd_amount": "10"}]}
            raise AssertionError(path)

    monkeypatch.setattr(lbot.marketdata, "Rest", FakeRest)
    monkeypatch.setattr(lbot.envs, "get_env", lambda env: SimpleNamespace(rest=env))

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    asyncio.run(scan.books(["AAA"], samples=5, gap_s=0.0))
    out = capsys.readouterr().out.splitlines()
    return next(line for line in out if line.startswith("AAA") and line.split()[1] == "RH").split()[6]


def test_tools2_review_one_empty_sample_of_five_is_marked(monkeypatch, capsys):
    deep = {"bids": [{"price": "99.99", "remaining_base_amount": "100"}],
            "asks": [{"price": "100.01", "remaining_base_amount": "100"}]}
    cell = _scan(monkeypatch, capsys, lambda n: {"bids": deep["bids"], "asks": []} if n == 3 else deep)
    assert cell == "1.00*"


def test_tools2_review_an_always_empty_book_prints_n_a(monkeypatch, capsys):
    cell = _scan(monkeypatch, capsys, lambda n: {"bids": [], "asks": []})
    assert cell.lower() == "n/a"


def test_tools2_review_an_always_deep_book_is_unchanged(monkeypatch, capsys):
    deep = {"bids": [{"price": "99.99", "remaining_base_amount": "100"}],
            "asks": [{"price": "100.01", "remaining_base_amount": "100"}]}
    assert _scan(monkeypatch, capsys, lambda n: deep) == "1.00"
