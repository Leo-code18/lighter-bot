"""Regression tests for independent audit 2's new findings (N1-N9)."""
import asyncio
import dataclasses
import logging
import math

import pytest

from fake_lighter import FakeLighter
from lbot import config as cfgmod
from lbot.config import Creds, SecretFilter
from lbot.envs import ENVS
from lbot.lighter_exchange import LighterExchange
from lbot.marketdata import Rest
from lbot.orders import Approved, Cancel, LiveOrder, Modify, Place, _mint
from lbot.ratelimit import SlidingWindow
from lbot.risk import CORRUPT, DayStore, RiskManager
from lbot.signer_port import SendError
from conftest import BTC, ETH, SOL
from test_lighter_exchange import FakeRest, FakeSigner, place
from test_risk import View


def rm(cfg, clock, tmp_path, store=True):
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, {"BTC": BTC, "ETH": ETH, "SOL": SOL}, tmp_path, clock=clock,
                    day_store=DayStore(tmp_path / "day.json") if store else None)
    r.view = View(clock)
    return r


# ------------------------------------------------------------------ N1 (HIGH): rebase cannot clear a loss halt
def test_kill_rebase_resume_cannot_get_round_the_loss_halt(cfg, clock, tmp_path):
    r = rm(cfg, clock, tmp_path)
    r.tick_day(500.0)
    r.tick_day(480.0)                                    # -20: halt (and the bot auto-flattens)
    assert r.loss_halt
    r.paused = "killed from console"                     # flat, paused, nothing resting ...
    out = r.rebase(-20.0)                                # ... and any amount
    assert out.startswith("refused") and r.loss_halt
    r.resume()
    assert r.halted() and "daily loss" in r.halted()[0]
    r2 = rm(cfg, clock, tmp_path)                        # and a restart keeps it
    r2.tick_day(480.0)
    assert r2.halted() and "daily loss" in r2.halted()[0]


# ------------------------------------------------------------------ N2: the kill path never blocks on the budget
@pytest.mark.asyncio
async def test_nonce_read_does_not_block_when_the_budget_is_gone(feed, cfg, clock):
    lim = SlidingWindow(1, clock=clock)
    lim.try_acquire(1)                                    # budget spent for the next 60 s
    rest = Rest("https://example.invalid", limiter=lim)
    e = LighterExchange(env=ENVS["testnet"], creds=Creds("testnet", 7, 5, "k" * 64), specs=feed.specs, feed=feed,
                        rest=rest, limiter=lim, cfg=cfg, mode="testnet", signer=FakeSigner(), clock=clock)
    e.orders[1] = LiveOrder(1, "BTC", False, 79900.0, 0.001, 0.001, clock.t, clock.t, "open")
    e.approver = lambda op: _mint(op)
    t0 = asyncio.get_running_loop().time()
    rep = await asyncio.wait_for(e.submit([_mint(Cancel("BTC", 1))]), 6.0)
    assert asyncio.get_running_loop().time() - t0 < 4.0          # gave up within ~2 s, did not wait ~60 s
    assert not rep.results[0].ok and "nonce-error" in rep.results[0].detail
    assert not rep.rate_limited                                  # our own budget is not a venue 429


# ------------------------------------------------------------------ N3: corrupt state stays paused across restarts
def test_corrupt_state_pause_survives_restart_and_bad_file_is_kept(cfg, clock, tmp_path):
    (tmp_path / "day.json").write_text("[1, 2", encoding="utf-8")
    r = rm(cfg, clock, tmp_path)
    r.tick_day(500.0)
    assert r.paused and "unreadable" in r.paused
    assert list(tmp_path.glob("day.json.corrupt-*"))             # kept for a human
    r2 = rm(cfg, clock, tmp_path)                                # restart: still paused
    r2.tick_day(500.0)
    assert r2.paused and "unreadable" in r2.paused
    assert r2.resume() == "resumed"
    r3 = rm(cfg, clock, tmp_path)                                # acknowledged: gone for good
    r3.tick_day(500.0)
    assert r3.paused is None


@pytest.mark.parametrize("content", ['{"date": "%s", "start_equity": "nan"}', '"just a string"', '[]'])
def test_unusable_day_files_are_corrupt(tmp_path, clock, cfg, content):
    r = rm(cfg, clock, tmp_path)
    (tmp_path / "day.json").write_text(content.replace("%s", r.utc_day()) if "%s" in content else content,
                                       encoding="utf-8")
    assert r.day.load(r.utc_day()) is CORRUPT


def test_a_day_state_that_cannot_be_written_pauses(cfg, clock, tmp_path):
    r = rm(cfg, clock, tmp_path)
    r.day.save = lambda *a, **k: False
    r.tick_day(500.0)
    assert r.paused and "cannot write" in r.paused


# ------------------------------------------------------------------ N4: unconfirmed modify counts both prices
@pytest.fixture
def ex(feed, cfg, clock, tmp_path):
    e = LighterExchange(env=ENVS["testnet"], creds=Creds("testnet", 7, 5, "k" * 64), specs=feed.specs, feed=feed,
                        rest=FakeRest(), limiter=SlidingWindow(60, clock=clock), cfg=cfg, mode="testnet",
                        signer=FakeSigner(), clock=clock)
    risk = RiskManager(cfgmod.risk_params(cfg), 500.0, feed.specs, tmp_path, clock=clock)
    e.approver = risk.approve
    return e


@pytest.mark.asyncio
async def test_gate_counts_both_prices_after_an_unconfirmed_modify(ex, cfg, clock, tmp_path):
    await ex.submit([place(1, price=79968.4)])
    ex.orders[1].status = "open"
    ex.signer.script = [SendError(502, None, "bad gateway")]
    await ex.submit([_mint(Modify("BTC", 1, 79900.0, 0.001))])   # outcome unknown
    assert ex.orders[1].alt == (79968.4, 0.001)

    class V(View):
        def live_orders(s, sym=None):
            return ex.live_orders(sym)
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, ex.specs, tmp_path, clock=clock)
    r.view = V(clock)
    from lbot.orders import Veto
    with pytest.raises(Veto) as e:                                # the venue may still hold the bid @79968.4
        r.approve(Place("BTC", True, 79948.4, 0.001, 9))
    assert e.value.reason == "self-cross"
    ex.handle_account_msg({"type": "update/account_all_orders", "orders": {"1": [
        {"market_index": BTC.market_id, "client_order_index": 1, "status": "open", "price": "79900.0",
         "remaining_base_amount": "0.001"}]}})
    assert ex.orders[1].alt is None                               # confirmed: only the new price counts
    r.approve(Place("BTC", True, 79948.4, 0.001, 9))


# ------------------------------------------------------------------ N5: stuck-cancel backoff
@pytest.mark.asyncio
async def test_stuck_cancels_back_off(ex, clock):
    await ex.submit([place(1)])
    await ex.submit([_mint(Cancel("BTC", 1))])
    sends = []
    for _ in range(120):                                          # 2 minutes of a venue that ignores cancels
        clock.advance(1.0)
        sends += ex.stuck_cancels(clock.t)
    assert 3 <= len(sends) <= 7                                   # 4, 8, 16, 32, 60 ... not 30 retries


# ------------------------------------------------------------------ N6: snapshot prunes; outage fills recovered
@pytest.mark.asyncio
async def test_order_snapshot_prunes_ghosts(ex, clock):
    await ex.submit([place(1), place(2, is_ask=True, price=80100.0)])
    for o in ex.orders.values():
        o.status, o.modified = "open", clock.t - 60
    ex.handle_account_msg({"type": "subscribed/account_all_orders", "orders": {"1": [
        {"market_index": BTC.market_id, "client_order_index": 2, "status": "open"}]}})
    assert set(ex.orders) == {2}


def test_fills_during_an_outage_are_not_lost(ex, clock):
    fills = []
    ex.on_fill = fills.append
    new_ms = int(clock.t * 1000) + 5000
    trade = {"trade_id": 501, "market_id": BTC.market_id, "price": "80000.0", "size": "0.001",
             "ask_account_id": 99, "bid_account_id": 7, "is_maker_ask": True, "timestamp": new_ms}
    old = dict(trade, trade_id=500, timestamp=int(clock.t * 1000) - 60_000)
    ex.handle_account_msg({"type": "subscribed/account_all", "positions": {}, "trades": {"1": [old, trade]}})
    assert [f.cid for f in fills] == [0] and len(fills) == 1      # only the newer one counts


# ------------------------------------------------------------------ N7: token list is bounded
def test_auth_token_list_stays_small():
    n0 = len(SecretFilter._secrets)
    for i in range(500):
        SecretFilter.register_token(f"1800000000:7:5:{i:032x}")
    assert len(SecretFilter._secrets) - n0 <= 16


# ------------------------------------------------------------------ N8: orphans without a client index
@pytest.mark.asyncio
async def test_hand_placed_orphan_is_cancelled_by_order_index(ex):
    async def get(path, params=None, headers=None):
        if path == "/api/v1/accountActiveOrders":
            return {"orders": [{"market_index": BTC.market_id, "client_order_index": 0, "order_index": 4242,
                                "is_ask": True, "price": "81000.0", "remaining_base_amount": "0.001"}]}
        return await FakeRest.get(FakeRest(), path, params, headers)
    ex.rest.get = get
    await ex._clear_orphans()
    assert [kw["cid"] for k, kw in ex.signer.signed if k == "cancel"] == [4242]


# ------------------------------------------------------------------ N9: defence in depth
def test_approved_cannot_be_forged_with_dataclasses_replace(cfg, clock, tmp_path):
    r = rm(cfg, clock, tmp_path, store=False)
    a = r.approve(Cancel("BTC", 1))
    with pytest.raises(PermissionError):
        dataclasses.replace(a, op=Place("BTC", False, 1.0, 999.0, 2))
    with pytest.raises(PermissionError):
        Approved(Place("BTC", False, 1.0, 1.0, 3))


def test_adapter_refuses_creds_of_another_env(feed, cfg):
    with pytest.raises(ValueError):
        LighterExchange(env=ENVS["testnet"], creds=Creds("rh_testnet", 7, 5, "k" * 64), specs=feed.specs,
                        feed=feed, rest=FakeRest(), limiter=SlidingWindow(60), cfg=cfg, mode="testnet",
                        signer=FakeSigner())
