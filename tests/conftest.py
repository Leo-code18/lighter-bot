import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lbot import config as cfgmod
from lbot.engine import Engine
from lbot.envs import ENVS
from lbot.journal import Journal
from lbot.marketdata import LighterFeed
from lbot.markets import MarketSpec
from lbot.paper import PaperExchange
from lbot.ratelimit import SlidingWindow
from lbot.reference import Reference
from lbot.risk import RiskManager


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


BTC = MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0)
ETH = MarketSpec("ETH", 0, 2, 4, 0.005, 10.0)
SOL = MarketSpec("SOL", 3, 3, 3, 0.1, 10.0)


@pytest.fixture
def clock():
    return Clock()


def set_book(feed, sym, bids, asks, now, nonce=1):
    """bids/asks: list of (price, size) floats."""
    bk = feed.books[sym]
    sp = bk.spec
    bk.snapshot({"bids": [{"price": f"{p:.{sp.price_dec}f}", "size": f"{s:.{sp.size_dec}f}"} for p, s in bids],
                 "asks": [{"price": f"{p:.{sp.price_dec}f}", "size": f"{s:.{sp.size_dec}f}"} for p, s in asks],
                 "nonce": nonce}, now)


@pytest.fixture
def feed(clock):
    specs = {"BTC": BTC, "ETH": ETH, "SOL": SOL}
    f = LighterFeed(ENVS["rh"], specs, readonly=True, clock=clock)
    set_book(f, "BTC", [(80000.0, 1.0), (79999.0, 2.0)], [(80001.0, 1.0), (80002.0, 2.0)], clock.t)
    set_book(f, "ETH", [(2400.00, 20.0)], [(2400.10, 20.0)], clock.t)
    set_book(f, "SOL", [(100.000, 300.0)], [(100.010, 300.0)], clock.t)
    return f


@pytest.fixture
def cfg(tmp_path):
    c = copy.deepcopy(cfgmod.DEFAULTS)
    c["_root"] = str(tmp_path)
    c["markets"] = ["BTC", "ETH", "SOL"]
    return c


def make_ref(clock, cfg, feed, warm=True, prices=None):
    r = cfg["ref"]
    ref = Reference(["binance", "hyperliquid"], r["max_age_s"], r["max_div_bps"], r["basis_tau_s"],
                    r["basis_max_bps"], warm_s=20.0, clock=clock)
    prices = prices or {"BTC": 80000.5, "ETH": 2400.05, "SOL": 100.005}
    for sym, p in prices.items():
        for src in ("binance", "hyperliquid"):
            ref.update(src, sym, p, clock.t)
        ref.observe_lighter(sym, feed.books[sym].mid)
    if warm:
        clock.advance(25)
        refresh(clock, feed, ref, prices)
        for sym in prices:
            ref.observe_lighter(sym, feed.books[sym].mid)
    return ref


def refresh(clock, feed, ref, prices=None):
    """Re-stamp books and reference sources so nothing counts as stale."""
    prices = prices or {s: feed.books[s].mid for s in feed.books}
    for sym, bk in feed.books.items():
        bk.updated = clock.t
        for src in ("binance", "hyperliquid"):
            ref.update(src, sym, prices[sym], clock.t)


def build_engine(cfg, feed, clock, variant=None, capital=500.0, ref=None, lat=(0.3, 0.3, 0.4)):
    ref = ref or make_ref(clock, cfg, feed)
    specs = feed.specs
    ex = PaperExchange(feed, specs, capital, lat[0], lat[1], 0.0, clock=clock, latency_taker_s=lat[2])
    risk = RiskManager(cfgmod.risk_params(cfg, variant), capital, specs, Path(cfg["_root"]), clock=clock)
    j = Journal(Path(cfg["_root"]) / "logs" / "t", prefix="t")
    lim = SlidingWindow(cfg["limits"]["requests_per_min"], clock=clock)
    eng = Engine(name="t", cfg=cfg, mode="paper", specs=specs, feed=feed, ref=ref, exchange=ex, risk=risk,
                 journal=j, limiter=lim, variant=variant, clock=clock)
    feed.on_trades.append(ex.on_trades)
    feed.on_book.append(ex.on_book)
    return eng
