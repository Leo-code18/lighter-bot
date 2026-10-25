"""Regression tests for every finding of independent audit 1 (docs/audit-1.md)."""
import asyncio
import json
import logging
import sys
import uuid
from pathlib import Path

import pytest

from fake_lighter import FakeLighter
from lbot import config as cfgmod
from lbot import singleton
from lbot.config import Creds, SecretFilter, scrub
from lbot.envs import ENVS
from lbot.lighter_exchange import LighterExchange, limiter_free
from lbot.orders import Cancel, CancelAll, Modify, Place, Veto, _mint
from lbot.ratelimit import SlidingWindow
from lbot.risk import CORRUPT, DayStore, RiskManager
from lbot.signer_port import SendError
from conftest import BTC, ETH, SOL
from test_lighter_exchange import FakeRest, FakeSigner, place
from test_live_path import build
from test_engine import quotes, settle, step
from test_risk import View


# ------------------------------------------------------------------ 1 (HIGH): orphans at startup
@pytest.mark.asyncio
async def test_startup_with_orphans_goes_through_the_real_wiring(feed, cfg, clock, tmp_path, monkeypatch):
    """App._build_exchange must wire the risk gate BEFORE start(): orphan cancels at startup need it."""
    import lbot.lighter_exchange as lx
    from lbot.app import App
    fl = FakeLighter(feed, feed.specs, clock=clock)
    fl.orders[555] = {"market_index": BTC.market_id, "client_order_index": 555, "is_ask": True,
                      "price": "80500.0", "remaining_base_amount": "0.001", "initial_base_amount": "0.001",
                      "status": "open", "order_index": 9, "reduce_only": False, "time_in_force": "post-only"}

    class Wired(lx.LighterExchange):
        def __init__(self, **kw):
            kw.update(signer=fl, clock=clock)
            super().__init__(**kw)
            self.rest = fl
            fl.push = self.handle_account_msg

        async def start(self, background=True):
            await super().start(background=False)
    monkeypatch.setattr(lx, "LighterExchange", Wired)
    c = dict(cfg)
    c["env"], c["mode"] = "testnet", "testnet"
    app = App(c, "testnet", False)
    app.creds = Creds("testnet", 7, 5, "k" * 64)
    app.specs, app.feed = feed.specs, feed
    from conftest import make_ref
    app.ref = make_ref(clock, cfg, feed)
    await app._build_exchange(ENVS["testnet"])
    ex = app.engines["main"].ex
    assert 555 not in fl.orders                                      # the orphan was cancelled
    assert ex.approver is not None and ex.halt_check is not None
    for fn in app.extra_stoppers:
        r = fn()
        if asyncio.iscoroutine(r):
            await r


# ------------------------------------------------------------------ 2 (HIGH): rejected native cancel-all
@pytest.mark.asyncio
async def test_stop_works_when_the_native_cancel_all_is_rejected(feed, cfg, clock, tmp_path):
    eng, ex, fl = await build(cfg, feed, clock, tmp_path)
    await settle(eng, clock, feed, 25)
    assert len(fl.orders) == 6
    real = fl.send

    async def reject_cancel_all(signed):
        if any(json.loads(x.tx_info)["kind"] == "cancel_all" for x in signed):
            raise SendError(400, 21120, "invalid signature")
        return await real(signed)
    fl.send = reject_cancel_all
    (tmp_path / "STOP").write_text("")
    await settle(eng, clock, feed, 15)                               # 3 s
    assert fl.orders == {} and ex.live_orders() == []


# ------------------------------------------------------------------ 3 (HIGH): loss halt persisted
def test_loss_halt_survives_a_restart_after_partial_recovery(cfg, clock, tmp_path):
    store = DayStore(tmp_path / "day.json")
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, {"BTC": BTC}, tmp_path, day_store=store, clock=clock)
    r.view = View(clock)
    r.tick_day(500.0)
    r.tick_day(484.0)                                                # -16: halt
    assert r.loss_halt
    r2 = RiskManager(cfgmod.risk_params(cfg), 500.0, {"BTC": BTC}, tmp_path, day_store=store, clock=clock)
    r2.view = View(clock)
    r2.tick_day(486.0)                                               # recovered to -14, then restarted
    assert r2.halted() and "daily loss" in r2.halted()[0]


def test_corrupt_day_file_fails_closed(cfg, clock, tmp_path):
    p = tmp_path / "day.json"
    p.write_text("{not json", encoding="utf-8")
    store = DayStore(p)
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, {"BTC": BTC}, tmp_path, day_store=store, clock=clock)
    r.view = View(clock)
    assert store.load(r.utc_day()) is CORRUPT
    r.tick_day(500.0)
    assert r.halted() and "unreadable" in r.halted()[0]
    assert r.resume() == "resumed"                                   # a human looked; trading may continue


# ------------------------------------------------------------------ 4 (MED): hung send
@pytest.mark.asyncio
async def test_a_hung_send_times_out_as_unknown_outcome(feed, cfg, clock):
    sig = FakeSigner()

    async def hang(signed):
        await asyncio.sleep(30)
    sig.send = hang
    e = LighterExchange(env=ENVS["testnet"], creds=Creds("testnet", 7, 5, "k" * 64), specs=feed.specs, feed=feed,
                        rest=FakeRest(), limiter=SlidingWindow(60, clock=clock), cfg=cfg, mode="testnet",
                        signer=sig, clock=clock)
    e.send_timeout_s = 0.2
    rep = await asyncio.wait_for(e.submit([place(1)]), 3.0)
    assert rep.results[0].detail == "unknown-outcome" and e._nonce_dirty


# ------------------------------------------------------------------ 5 (MED): 5xx, nonce text, dirty on rejection
@pytest.fixture
def ex(feed, cfg, clock, tmp_path):
    e = LighterExchange(env=ENVS["testnet"], creds=Creds("testnet", 7, 5, "k" * 64), specs=feed.specs, feed=feed,
                        rest=FakeRest(), limiter=SlidingWindow(60, clock=clock), cfg=cfg, mode="testnet",
                        signer=FakeSigner(), clock=clock)
    risk = RiskManager(cfgmod.risk_params(cfg), 500.0, feed.specs, tmp_path, clock=clock)
    e.approver = risk.approve
    return e


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [502, 503, 0])
async def test_gateway_errors_are_unknown_outcomes(ex, status):
    ex.signer.script = [SendError(status, None, "bad gateway")]
    rep = await ex.submit([place(1)])
    assert rep.results[0].detail == "unknown-outcome"
    assert 1 in ex.orders and ex._nonce_dirty                      # kept pending, not silently dropped


@pytest.mark.asyncio
async def test_nonce_error_recognised_by_its_message(ex):
    ex.signer.script = [SendError(400, 29999, "Invalid Nonce for api key")]
    rep = await ex.submit([place(1)])
    assert rep.results[0].ok                                         # re-read nextNonce and re-signed once


@pytest.mark.asyncio
async def test_any_rejection_marks_the_nonce_dirty(ex):
    await ex.submit([place(1)])
    assert not ex._nonce_dirty
    ex.signer.script = [SendError(400, 21706, "something else")]
    await ex.submit([place(2, is_ask=True, price=80100.0)])
    assert ex._nonce_dirty


# ------------------------------------------------------------------ 6 (MED): send-time re-check, batch-aware gate
@pytest.mark.asyncio
async def test_stale_approval_is_refused_at_send_but_cancels_still_go(ex, clock):
    old = _mint(Place("BTC", False, 79900.0, 0.001, 1), "quote", clock.t - 5.0)
    rep = await ex.submit([old])
    assert rep.results[0].detail == "stale-approval" and ex.signer.batches == []


@pytest.mark.asyncio
async def test_a_halt_after_approval_blocks_creates_not_cancels(ex, clock, tmp_path):
    await ex.submit([place(1)])
    ex.halt_check = lambda: ("STOP file", False)
    rep = await ex.submit([_mint(Place("BTC", True, 80100.0, 0.001, 2), "quote", clock.t),
                           _mint(Cancel("BTC", 1), "cancel", clock.t)])
    assert rep.results[0].detail == "halted-before-send" and rep.results[1].ok
    ex.halt_check = lambda: ("daily loss", True)                     # reduce-only exits still pass a loss halt
    ex.positions["BTC"] = 0.002
    rep = await ex.submit([_mint(Place("BTC", True, 79990.0, 0.001, 3, "ioc", True, "unwind"), "unwind", clock.t)])
    assert rep.results[0].ok


def test_approvals_in_one_batch_see_each_other(cfg, clock, tmp_path):
    r = RiskManager(cfgmod.risk_params(cfg), 500.0, {"BTC": BTC, "ETH": ETH, "SOL": SOL}, tmp_path, clock=clock)
    r.view = View(clock)
    batch = [r.approve(Place("BTC", False, 79900.0, 0.0015, 1))]            # $120 bid
    with pytest.raises(Veto) as e:
        r.approve(Place("BTC", False, 79890.0, 0.0012, 2), batch=batch)     # +$96 -> $216 > $200
    assert e.value.reason == "max-inventory"
    with pytest.raises(Veto) as e:
        r.approve(Place("BTC", True, 79880.0, 0.001, 3), batch=batch)       # ask below our new bid
    assert e.value.reason == "self-cross"
    r.approve(Place("BTC", True, 80100.0, 0.001, 4), batch=batch)


# ------------------------------------------------------------------ 8 (MED): one live bot per machine
@pytest.mark.skipif(sys.platform != "win32", reason="named mutex is Windows-only")
def test_mutexes_are_machine_wide_and_fail_closed():
    assert all(n.startswith("Global\\") for n in list(singleton.BOT.values()) + list(singleton.SUPERVISOR.values()))
    name = f"Global\\lbot-test-{uuid.uuid4().hex}"
    assert singleton.acquire(name, fail_closed=True) is True
    assert singleton.acquire(name, fail_closed=True) is False


# ------------------------------------------------------------------ 9 (LOW): secrets in tracebacks and tokens
def test_tracebacks_are_scrubbed():
    secret = "tb-secret-" + uuid.uuid4().hex
    SecretFilter.register(secret)
    try:
        raise RuntimeError(f"boom {secret}")
    except RuntimeError:
        rec = logging.getLogger("x").makeRecord("x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    SecretFilter().filter(rec)
    assert secret not in logging.Formatter().format(rec)


def test_auth_tokens_are_registered_as_secrets():
    from lbot.signer_port import SdkSigner
    s = SdkSigner.__new__(SdkSigner)
    tok = "1800000000:7:5:" + uuid.uuid4().hex

    class C:
        def create_auth_token_with_expiry(self, ttl, api_key_index):
            return tok, None
    s.client, s.api_key_index = C(), 5
    assert s.auth_token(600) == tok
    assert scrub(f"Authorization: {tok}") == "Authorization: <redacted>"


# ------------------------------------------------------------------ 10 (LOW)
def test_adapter_refuses_real_money_outside_the_gated_live_path(feed, cfg):
    kw = dict(creds=Creds("rh", 7, 5, "k" * 64), specs=feed.specs, feed=feed, rest=FakeRest(),
              limiter=SlidingWindow(60), cfg=cfg, signer=FakeSigner())
    with pytest.raises(ValueError):
        LighterExchange(env=ENVS["rh"], mode="testnet", **kw)
    with pytest.raises(ValueError):
        LighterExchange(env=ENVS["rh"], mode="live", **kw)             # live_ok not passed
    LighterExchange(env=ENVS["rh"], mode="live", live_ok=True, **kw)
    with pytest.raises(ValueError):
        LighterExchange(env=ENVS["testnet"], mode="live", live_ok=True, **{**kw, "creds": Creds("testnet", 7, 5, "k" * 64)})


@pytest.mark.asyncio
async def test_leverage_is_not_set_while_halted(ex):
    ex.halt_check = lambda: ("STOP file", False)
    await ex._ensure_leverage({})
    assert ex.signer.batches == []


@pytest.mark.asyncio
async def test_shutdown_pauses_first_and_leaves_nothing(feed, cfg, clock, tmp_path):
    eng, ex, fl = await build(cfg, feed, clock, tmp_path)
    await settle(eng, clock, feed, 25)
    assert fl.orders
    await eng.shutdown(wait_s=2.0)
    assert eng.risk.paused == "shutting down"
    assert fl.orders == {}


def test_request_limits_are_validated():
    c = {**cfgmod.DEFAULTS, "_root": "."}
    c = cfgmod._merge(c, {"limits": {"requests_per_min": 120}})
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate(c)
    c = cfgmod._merge(cfgmod.DEFAULTS, {"quote": {"order_expiry_s": 60}})
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.validate(c)


@pytest.mark.asyncio
async def test_no_budget_means_no_housekeeping_send(clock):
    lim = SlidingWindow(1, clock=clock)
    lim.try_acquire(1)
    lim.wait_time = lambda n=1, reserve=0: 120.0                    # budget gone for longer than max_wait
    assert await limiter_free(lim) is False


def test_each_bot_has_its_own_log_and_console_channel():
    assert cfgmod.channel_name({"env": "rh"}, "live") == "live"
    assert cfgmod.channel_name({"env": "testnet"}, "testnet") == "testnet"
    assert cfgmod.channel_name({"env": "rh"}, "paper") == "paper-rh"
    assert cfgmod.channel_name({"env": "testnet"}, "paper") == "paper-testnet"


def test_ctl_requires_a_target_when_several_bots_run(tmp_path, capsys):
    import time
    from lbot import ctl
    logs = tmp_path / "logs"
    logs.mkdir()
    for ch in ("live", "paper-rh"):
        (logs / f"console-alive-{ch}.txt").write_text(f"{time.time():.0f} pid=1 {ch}", encoding="utf-8")
    assert ctl.main(["--dir", str(tmp_path), "--wait", "0.5", "status"]) == 2
    assert "--to" in capsys.readouterr().err


# ------------------------------------------------------------------ plausible items
@pytest.mark.asyncio
async def test_budget_counts_every_transaction_in_a_batch(feed, cfg, clock, tmp_path):
    eng, ex, fl = await build(cfg, feed, clock, tmp_path)
    used0 = eng.limiter.used()
    await settle(eng, clock, feed, 25)                               # first quotes: 6 creates
    creates = sum(1 for b in fl.sent for tx in b if tx["kind"] == "create")
    assert eng.limiter.used() - used0 >= creates


@pytest.mark.asyncio
async def test_reconcile_takes_the_venues_price_and_size(ex, clock):
    await ex.submit([place(1)])
    ex.orders[1].status = "open"
    ex.orders[1].modified = clock.t - 30

    async def get(path, params=None, headers=None):
        if path == "/api/v1/accountActiveOrders":
            return {"orders": [{"market_index": BTC.market_id, "client_order_index": 1, "is_ask": False,
                                "price": "79850.0", "remaining_base_amount": "0.00070"}]}
        return await FakeRest.get(FakeRest(), path, params, headers)
    ex.rest.get = get
    await ex.reconcile()
    assert ex.orders[1].price == 79850.0 and ex.orders[1].size == pytest.approx(0.0007)


def test_equity_marks_fills_since_the_last_poll(ex, feed):
    ex._ingest_account({"total_asset_value": "500.0", "positions": []})
    ex.handle_account_msg({"type": "update/account_all", "positions": {}, "trades": {"1": [
        {"trade_id": 77, "market_id": BTC.market_id, "price": "80000.0", "size": "0.01", "ask_account_id": 99,
         "bid_account_id": 7, "is_maker_ask": False, "maker_fee": 0, "taker_fee": 0}]}})
    feed.books["BTC"].snapshot({"bids": [{"price": "79000.0", "size": "1"}], "asks": [{"price": "79000.2", "size": "1"}],
                                "nonce": 3}, 1.0)
    assert ex.equity() == pytest.approx(500.0 + 0.01 * (79000.1 - 80000.0), abs=1e-6)
