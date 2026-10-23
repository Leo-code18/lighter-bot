"""Controls against adverse selection: fast reference pull, Lighter tape-flow guard, post-fill widening,
gross-aware inventory caps."""
import pytest

from lbot import config as cfgmod
from lbot.marketdata import Trade
from lbot.orders import Fill
from lbot.quoting import compute_quotes
from conftest import BTC, build_engine, refresh
from test_engine import quotes, settle, step


def test_extra_spread_widens_only_its_own_side():
    q = cfgmod.quote_params(cfgmod.DEFAULTS, "BTC")
    flat = compute_quotes(BTC, 80000.0, 79990.0, 80010.0, 0.0, 0.0, q, 200.0, 0.5)
    wide = compute_quotes(BTC, 80000.0, 79990.0, 80010.0, 0.0, 0.0, q, 200.0, 0.5, bid_extra_bps=3.0)
    assert wide.bid.price < flat.bid.price and wide.ask.price == flat.ask.price
    wide = compute_quotes(BTC, 80000.0, 79990.0, 80010.0, 0.0, 0.0, q, 200.0, 0.5, ask_extra_bps=3.0)
    assert wide.ask.price > flat.ask.price and wide.bid.price == flat.bid.price


def with_q(cfg, **q):
    cfg["quote"].update(q)
    return cfg


@pytest.mark.asyncio
async def test_fast_reference_move_pulls_the_threatened_side(feed, cfg, clock):
    eng = build_engine(with_q(cfg, fast_move_bps=0.8), feed, clock)
    await settle(eng, clock, feed, 25)
    assert all(quotes(eng))
    px = 80000.5 * 1.0002                                    # +2 bps in one 200 ms step: too small for the
    for _ in range(3):                                       # slow 4 bps/1 s guard, enough for the fast one
        clock.advance(0.1)
        refresh(clock, feed, eng.ref, {"BTC": px, "ETH": 2400.05, "SOL": 100.005})
        await eng.tick()
    bid, ask = quotes(eng)
    assert eng.pulls["fast"] >= 1
    assert not ask or ask[0].status == "cancelling"
    assert bid and bid[0].status != "cancelling"


@pytest.mark.asyncio
async def test_fast_pull_is_off_by_default(feed, cfg, clock):
    eng = build_engine(cfg, feed, clock)
    await settle(eng, clock, feed, 25)
    px = 80000.5 * 1.0002
    for _ in range(3):
        clock.advance(0.1)
        refresh(clock, feed, eng.ref, {"BTC": px, "ETH": 2400.05, "SOL": 100.005})
        await eng.tick()
    assert eng.pulls["fast"] == 0 and quotes(eng)[1]


@pytest.mark.asyncio
async def test_tape_flow_spike_pulls_the_side_it_runs_into(feed, cfg, clock):
    eng = build_engine(with_q(cfg, flow_k=3.0, flow_min_usd=1000.0), feed, clock)
    await settle(eng, clock, feed, 25)
    assert quotes(eng)[1]
    feed_trades = [Trade("BTC", 900 + i, 80001.0, 0.02, 0, True, 1, 2) for i in range(3)]   # $4.8k lifted
    for cb in feed.on_trades:
        cb("BTC", feed_trades)
    await settle(eng, clock, feed, 4)
    assert eng.pulls["flow"] >= 1
    bid, ask = quotes(eng)
    assert not ask or ask[0].status == "cancelling"           # buyers sweeping up: the ask is the danger
    assert bid
    await settle(eng, clock, feed, 40)                         # flow stops: it comes back
    assert quotes(eng)[1] and quotes(eng)[1][0].status != "cancelling"


@pytest.mark.asyncio
async def test_small_flow_does_not_pull(feed, cfg, clock):
    eng = build_engine(with_q(cfg, flow_k=3.0, flow_min_usd=1000.0), feed, clock)
    await settle(eng, clock, feed, 25)
    for cb in feed.on_trades:
        cb("BTC", [Trade("BTC", 1, 80001.0, 0.001, 0, True, 1, 2)])
    await settle(eng, clock, feed, 6)
    assert eng.pulls["flow"] == 0


@pytest.mark.asyncio
async def test_post_fill_widens_the_filled_side_temporarily(feed, cfg, clock):
    eng = build_engine(with_q(cfg, post_fill_bps=8.0, post_fill_s=3.0), feed, clock)
    await settle(eng, clock, feed, 25)
    ask0 = quotes(eng)[1][0].price
    px = 80000.5
    eng.ex.on_fill(Fill("BTC", True, ask0, 0.0005, clock.t, 0))      # our ask just got filled
    await settle(eng, clock, feed, 12)
    ask_wide = quotes(eng)[1][0].price
    assert ask_wide > ask0 + px * 6e-4                                # ~8 bps wider
    await settle(eng, clock, feed, 40)                                # timer over: back to normal width
    assert quotes(eng)[1][0].price < ask_wide


@pytest.mark.asyncio
async def test_fill_journal_carries_the_diagnostics(feed, cfg, clock, tmp_path):
    import json
    eng = build_engine(cfg, feed, clock)
    await settle(eng, clock, feed, 25)
    eng.ex.on_fill(Fill("BTC", False, 79990.0, 0.0005, clock.t, 0))
    eng.journal.close()
    rows = [json.loads(line) for f in (tmp_path / "logs" / "t").glob("t-*.jsonl") for line in open(f)]
    fill = [r for r in rows if r["kind"] == "fill"][0]
    assert {"refmv250", "refmv1s", "flow1s", "imb", "edge_bps", "fair"} <= set(fill)


@pytest.mark.asyncio
async def test_gross_budget_shrinks_the_cap_instead_of_spamming_vetoes(feed, cfg, clock):
    eng = build_engine(cfg, feed, clock)
    await settle(eng, clock, feed, 25)
    # ETH and SOL hold $170 long each (below the unwind trigger): with their resting orders that uses up
    # the $400 gross budget, so flat BTC may not add risk in either direction
    eng.ex.book.apply(Fill("ETH", False, 2400.05, 170 / 2400.05, clock.t, 0))
    eng.ex.book.apply(Fill("SOL", False, 100.005, 170 / 100.005, clock.t, 0))
    v0 = sum(eng.risk.vetoes.values())
    # the injected positions put the worst case over budget (no real fill can do that: a fill turns resting
    # exposure into position); the engine must shrink / cancel adding orders until it is back inside
    await settle(eng, clock, feed, 60)
    gross = sum(eng.risk.worst_abs_usd(s) for s in eng.specs)
    assert gross <= eng.rp["max_gross_usd"] + 1e-6
    bid, ask = quotes(eng, "BTC")
    assert not bid or bid[0].size * bid[0].price < 80 - 1            # BTC only gets what is left over
    assert quotes(eng, "ETH")[1] and quotes(eng, "SOL")[1]             # reducing (selling) is still quoted
    assert sum(eng.risk.vetoes.values()) - v0 < 5                      # and nobody kept trying
