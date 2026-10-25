"""`python -m lbot selftest`: a short, TESTNET-ONLY check of the order lifecycle the bot depends on.

It places one minimum-size post-only order 2% away from the market (it cannot fill), then checks,
against the exchange's own answers (REST accountActiveOrders), that:
  1. a post-only order is accepted and rests,
  2. modify changes the price,
  3. modify's size argument is the new TOTAL size (not a delta),
  4. cancel by client order index removes it,
  5. a post-only order that would cross is refused and never rests,
  6. the native cancel-all transaction (immediate) removes every order (the bot's kill path sends it
     first and falls back to per-order cancels 4 s later, so a FAIL here is serious but not fatal),
  7. the account WebSocket reports the same orders.
Then it cancels everything and exits 0 (all passed) or 1. It refuses to run on a real-money exchange.
"""
from __future__ import annotations

import asyncio
import logging
import time

from . import config as cfgmod
from .envs import TEST_ENVS, EnvError, get_env
from .marketdata import LighterFeed, Rest, load_specs
from .orders import Cancel, CancelAll, Modify, Place
from .ratelimit import SlidingWindow
from .risk import RiskManager
from .signer_port import SignError

log = logging.getLogger("lbot.selftest")


class _View:
    """Just enough RiskView for approve(): fair = book mid, no guards, flat account."""

    def __init__(self, ex, feed):
        self.ex, self.feed = ex, feed

    def now(self): return time.time()
    def fair(self, s): return self.feed.books[s].mid
    def mark(self, s): return self.feed.books[s].mid
    def pos_units(self, s): return self.ex.pos_units(s)
    def live_orders(self, sym=None): return self.ex.live_orders(sym)
    def equity(self): return self.ex.equity() or 1.0
    def liq_distance_pct(self, s): return None
    def guard_reasons(self, s): return []
    def order(self, cid): return self.ex.order(cid)


async def _default_factory(cfg: dict):
    env = get_env(cfg["env"])
    creds = cfgmod.load_creds(cfgmod.Path(cfg["_root"]))
    cfgmod.check_creds_match(cfg, creds)
    cfgmod.install_secret_filter(creds)
    lim = SlidingWindow(cfg["limits"]["requests_per_min"])
    rest = Rest(env.rest, limiter=lim)
    await rest.__aenter__()
    specs = await load_specs(rest, env, ["BTC"])
    feed = LighterFeed(env, specs, readonly=False)
    from .lighter_exchange import LighterExchange
    ex = LighterExchange(env=env, creds=creds, specs=specs, feed=feed, rest=rest, limiter=lim, cfg=cfg,
                         mode="testnet")
    return env, rest, feed, ex, lim


async def run_selftest(cfg: dict, factory=None, *, settle_s: float = 6.0) -> int:
    if cfg["env"] not in TEST_ENVS:
        print(f"selftest only runs on a test exchange, config env is {cfg['env']!r}: refusing")
        return 2
    if factory is None:
        from . import singleton
        if not singleton.acquire(singleton.BOT["testnet"], fail_closed=True):
            print("a testnet bot is running: stop it first (selftest cancels leftover orders, its too)")
            return 2
    try:
        cfgmod.check_live_gate(cfg, "testnet", False)
        env, rest, feed, ex, lim = await (factory or _default_factory)(cfg)
    except (EnvError, cfgmod.ConfigError) as e:
        print(cfgmod.scrub(f"selftest cannot start: {e}"))
        return 2
    results: list[tuple[str, bool, str]] = []

    def ok(name, cond, detail=""):
        results.append((name, bool(cond), detail))
        print(cfgmod.scrub(f"  [{'PASS' if cond else 'FAIL'}] {name} {detail}"))

    feed_task = asyncio.create_task(feed.run())
    rc = 1
    try:
        if not await feed.wait_ready(30.0):
            print("no market data from the test exchange within 30 s")
            return 2
        p = cfgmod.risk_params(cfg)
        p["max_dev_bps"] = 500.0
        risk = RiskManager(p, cfg["capital_usd"], ex.specs, cfgmod.Path(cfg["_root"]), view=_View(ex, feed),
                           clock=ex.clock)
        ex.approver = risk.approve
        try:
            await ex.start()
        except SignError as e:
            print(cfgmod.scrub(f"selftest cannot start: {e}"))
            return 2
        sp = ex.specs["BTC"]
        mid = feed.books["BTC"].mid
        base_cid = int(time.time() * 1000) % 10**12 * 10
        c1, c2, c3 = base_cid + 1, base_cid + 2, base_cid + 3
        size = sp.min_size(mid * 0.98, buffer=1.3)

        async def active(cid=None):
            await lim.acquire(1, max_wait=70)
            orders = await ex._active_orders_rest()
            return {int(o.get("client_order_index", 0) or 0): o for o in orders if cid is None or
                    int(o.get("client_order_index", 0) or 0) == cid}

        async def until(pred, secs=settle_s):
            t0 = time.time()
            while time.time() - t0 < secs:
                if await pred():
                    return True
                await asyncio.sleep(1.0)
            return False

        print("1. post-only order rests")
        px0 = sp.floor_px(mid * 0.98)
        rep = await ex.submit([risk.approve(Place("BTC", False, px0, size, c1))])
        ok("submit accepted", rep.results[0].ok, rep.results[0].detail)
        ok("order visible in REST accountActiveOrders", await until(lambda: _has(active, c1)))
        ok("account websocket reports it open", await _wait_local(ex, c1, "open", settle_s),
           f"(local status {getattr(ex.order(c1), 'status', None)})")

        print("2. modify price")
        px1 = sp.floor_px(mid * 0.975)
        rep = await ex.submit([risk.approve(Modify("BTC", c1, px1, size, False))])
        ok("modify accepted", rep.results[0].ok, rep.results[0].detail)

        async def price_is_new():
            o = (await active(c1)).get(c1)
            return bool(o) and abs(float(o["price"]) - px1) < sp.tick / 2
        ok("REST shows the new price", await until(price_is_new), f"(wanted {px1})")

        print("3. modify size = new TOTAL size")
        size2 = sp.floor_sz(size * 1.5)
        rep = await ex.submit([risk.approve(Modify("BTC", c1, px1, size2, False))])
        ok("modify (size) accepted", rep.results[0].ok, rep.results[0].detail)

        async def size_is_total():
            o = (await active(c1)).get(c1)
            return bool(o) and abs(float(o["remaining_base_amount"]) - size2) < sp.step / 2
        got = (await active(c1)).get(c1, {})
        ok("REST remaining_base_amount equals the requested size", await until(size_is_total),
           f"(wanted {size2}, saw {got.get('remaining_base_amount')})")

        print("4. cancel by client order index")
        rep = await ex.submit([risk.approve(Cancel("BTC", c1))])
        ok("cancel accepted", rep.results[0].ok, rep.results[0].detail)

        async def gone():
            return c1 not in await active()
        ok("order gone from REST", await until(gone))

        print("5. a crossing post-only order never rests")
        ask = feed.books["BTC"].best_ask
        cross_px = sp.ceil_px(ask * 1.01)
        pos_before = ex.pos_units("BTC")
        rep = await ex.submit([risk.approve(Place("BTC", False, cross_px, size, c2))])
        await asyncio.sleep(settle_s)
        rest_has = c2 in await active()
        ok("crossing post-only did not rest", not rest_has)
        ok("and did not trade", abs(ex.pos_units("BTC") - pos_before) < sp.step / 2)

        print("6. native cancel-all (informational)")
        await ex.submit([risk.approve(Place("BTC", False, px0, size, c3))])
        await until(lambda: _has(active, c3))
        async with ex._lock:
            await ex._ensure_nonce()
            sig = ex.signer.cancel_all(nonce=ex._nonce)
            await lim.acquire(1, max_wait=70)
            try:
                await ex.signer.send([sig])
                ex._nonce += 1
                ex._nonce_dirty = False
            except Exception as e:  # noqa: BLE001
                ex._nonce_dirty = True
                print(cfgmod.scrub(f"     native cancel-all send failed: {e!r}"[:200]))

        async def none_left():
            return not await active()
        ok("native cancel-all removed the order (the bot's first kill mechanism)", await until(none_left))
        rc = 0 if all(r[1] for r in results) else 1
    finally:
        try:
            if ex.live_orders():
                await ex.submit([ex.approver(CancelAll(None))])
        except Exception as e:  # noqa: BLE001
            print(cfgmod.scrub(f"cleanup cancel failed: {e!r}"[:200]))
        feed.stop()
        feed_task.cancel()
        await asyncio.gather(feed_task, return_exceptions=True)
        try:
            await ex.stop()
        finally:
            await rest.close()
        print("\nselftest:", "ALL REQUIRED CHECKS PASSED" if rc == 0 else "FAILED (see above)")
    return rc


async def _has(active, cid) -> bool:
    return cid in await active()


async def _wait_local(ex, cid, status, secs) -> bool:
    t0 = time.time()
    while time.time() - t0 < secs:
        o = ex.order(cid)
        if o is not None and o.status == status:
            return True
        await asyncio.sleep(0.25)
    return False
