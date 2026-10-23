from lbot import config as cfgmod
from lbot.quoting import compute_quotes
from conftest import BTC, SOL


def q(**over):
    p = cfgmod.quote_params(cfgmod.DEFAULTS, "BTC")
    p.update(over)
    return p


def calc(inv=0.0, vol=0.0, fair=80000.0, bb=79990.0, ba=80010.0, spec=BTC, pull_bid=False, pull_ask=False, **over):
    return compute_quotes(spec, fair, bb, ba, inv, vol, q(**over), 200.0, 0.5, pull_bid, pull_ask)


def test_symmetric_when_flat():
    d = calc()
    assert d.bid and d.ask
    assert d.bid.price < 80000 < d.ask.price
    # half spread 4 bps of 80000 = 32 USD
    assert abs((80000 - d.bid.price) - 32.0) < 0.2 and abs((d.ask.price - 80000) - 32.0) < 0.2
    assert abs(d.bid.size - d.ask.size) <= BTC.step + 1e-12      # one step apart at most


def test_prices_on_tick_and_bid_floor_ask_ceil():
    d = calc(fair=80000.07)
    for t in (d.bid, d.ask):
        assert abs(t.price * 10 - round(t.price * 10)) < 1e-6
    assert d.bid.price <= 80000.07 * (1 - 4e-4) + 1e-9
    assert d.ask.price >= 80000.07 * (1 + 4e-4) - 1e-9


def test_never_crosses_the_touch():
    # a very tight half spread would sit inside the book: quotes must stay one tick behind the touch
    d = calc(half_spread_bps=0.1, min_edge_bps=0.05, bb=79999.0, ba=80001.0)
    assert d.bid.price <= 80001.0 - BTC.tick + 1e-9
    assert d.ask.price >= 79999.0 + BTC.tick - 1e-9
    assert d.bid.price < d.ask.price


def test_long_inventory_skews_down_and_shrinks_bid():
    flat = calc()
    long_ = calc(inv=150.0)           # 75% of the cap
    assert long_.bid.price < flat.bid.price and long_.ask.price < flat.ask.price
    assert long_.bid.size < flat.bid.size          # adding side shrinks
    assert long_.ask.size > flat.ask.size          # reducing side grows
    assert long_.skew_bps > 0


def test_short_inventory_mirror():
    flat = calc()
    short = calc(inv=-150.0)
    assert short.bid.price > flat.bid.price and short.ask.price > flat.ask.price
    assert short.ask.size < flat.ask.size and short.bid.size > flat.bid.size


def test_cap_stops_the_adding_side():
    assert calc(inv=200.0).bid is None and calc(inv=200.0).ask is not None
    assert calc(inv=-200.0).ask is None and calc(inv=-200.0).bid is not None
    assert calc(inv=500.0).bid is None          # beyond the cap behaves like the cap


def test_min_edge_holds_even_under_heavy_skew():
    d = calc(inv=150.0, skew_bps=40.0, half_spread_bps=3.0, min_edge_bps=2.0)
    assert d.ask.price >= 80000 * (1 + 2e-4) - 1e-9
    assert d.bid.price <= 80000 * (1 - 2e-4) + 1e-9


def test_vol_widens():
    wide = calc(vol=10.0, vol_mult=1.0)
    flat = calc(vol=0.0, vol_mult=1.0)
    assert wide.ask.price - wide.bid.price > flat.ask.price - flat.bid.price
    assert calc(vol=10.0, vol_mult=0.0).half_spread_bps == 4.0       # off by default


def test_pull_removes_side():
    assert calc(pull_bid=True).bid is None and calc(pull_bid=True).ask is not None
    assert calc(pull_ask=True).ask is None and calc(pull_ask=True).bid is not None


def test_size_meets_exchange_minimum_or_no_quote():
    d = calc(size_usd=5.0)         # below the $10 minimum
    assert d.bid is None and d.ask is None
    d = calc(size_usd=12.0)        # BTC's 0.0002 minimum is about $16 at this price
    assert d.bid is None
    d = calc(size_usd=20.0)
    assert d.bid is not None and d.bid.size * d.bid.price >= 10.0 and d.bid.size >= 0.0002


def test_sol_precision():
    d = compute_quotes(SOL, 100.0, 99.99, 100.01, 0.0, 0.0, cfgmod.quote_params(cfgmod.DEFAULTS, "SOL"), 200.0, 0.5)
    assert d.bid.price == round(d.bid.price, 3) and d.ask.size == round(d.ask.size, 3)
    assert d.ask.price - d.bid.price > 0.1


def test_adding_order_never_breaches_the_market_cap_if_filled():
    d = calc(inv=170.0)                  # $30 of room left below the $200 cap
    assert d.bid is not None and d.bid.size * d.bid.price <= 30.0 + 1e-6
    assert calc(inv=190.0).bid is None   # $10 of room is below the exchange minimum: no bid


def test_gross_room_limits_both_sides_when_flat():
    q = cfgmod.quote_params(cfgmod.DEFAULTS, "BTC")
    d = compute_quotes(BTC, 80000.0, 79990.0, 80010.0, 0.0, 0.0, q, 200.0, 0.5, room_usd=20.0)
    assert d.bid.size * d.bid.price <= 20.0 + 1e-6 and d.ask.size * d.ask.price <= 20.0 + 1e-6
    d = compute_quotes(BTC, 80000.0, 79990.0, 80010.0, 0.0, 0.0, q, 200.0, 0.5, room_usd=5.0)
    assert d.bid is None and d.ask is None
