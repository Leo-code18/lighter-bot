from lbot.reference import Reference
from conftest import Clock


def ref(mode, clock):
    return Reference(["binance", "hyperliquid"], 3.0, 12.0, 120.0, 60.0, warm_s=0.0, clock=clock, mode=mode)


def test_first_mode_prices_off_the_first_fresh_source_and_cross_checks_the_rest():
    c = Clock()
    r = ref("first", c)
    r.update("binance", "BTC", 80000.0)
    r.update("hyperliquid", "BTC", 80010.0)
    r.observe_lighter("BTC", 80000.0)              # basis: binance 1.0, hl 0.999875
    c.advance(1)
    r.update("binance", "BTC", 80040.0)            # binance moves 5 bps, hl has not updated yet
    q = r.quote("BTC")
    assert abs(q.fair - 80040.0) < 1e-6           # priced off binance alone
    assert q.div_bps > 4                          # the slow source shows up only as disagreement
    c.advance(3.5)                                 # binance goes silent: hyperliquid takes over
    r.update("hyperliquid", "BTC", 80020.0)
    q = r.quote("BTC")
    assert q.n_sources == 1 and abs(q.fair - 80020.0 * 0.999875) < 0.01


def test_mean_mode_averages():
    c = Clock()
    r = ref("mean", c)
    r.update("binance", "BTC", 80000.0)
    r.update("hyperliquid", "BTC", 80000.0)
    r.observe_lighter("BTC", 80000.0)
    r.update("binance", "BTC", 80040.0)
    assert abs(r.quote("BTC").fair - 80020.0) < 1e-6


def test_basis_absorbs_a_constant_offset_and_tracks_slowly():
    c = Clock()
    r = ref("first", c)
    r.update("binance", "BTC", 80100.0)           # USDT perp 12.5 bps above Lighter
    r.observe_lighter("BTC", 80000.0)
    assert abs(r.quote("BTC").fair - 80000.0) < 1e-6
    c.advance(1)
    r.update("binance", "BTC", 80140.0)           # a 5 bps jump passes straight through
    assert abs(r.quote("BTC").fair - 80000.0 * 80140.0 / 80100.0) < 0.01


def test_move_bps_and_staleness():
    c = Clock()
    r = ref("first", c)
    r.update("binance", "BTC", 80000.0)
    c.advance(0.5)
    r.update("binance", "BTC", 80016.0)
    assert abs(r.move_bps("BTC", 1.0) - 2.0) < 1e-6
    c.advance(10)
    assert r.move_bps("BTC", 1.0) == 0.0          # stale source: no signal
    assert r.quote("BTC") is None
