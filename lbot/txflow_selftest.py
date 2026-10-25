"""`python -m lbot selftest` with `env: txflow_testnet`: a short, TESTNET-ONLY check of the TxFlow order
lifecycle the bot depends on, against the venue's own answers (POST /info frontendOpenOrders):
  1. a post-only (Alo) order is accepted and rests, and orderUpdates gives us its oid,
  2. modify2 changes the price and keeps the oid (queue priority),
  3. modify2's size is the new TOTAL size (the adapter adds what already filled),
  4. cancelByCloid removes it,
  5. a post-only order that would cross is refused and never trades,
  6. CancelAll (one cancel action listing every order: TxFlow has no native cancel-all) removes everything,
  7. (if the testnet book obliges within 90 s) a joined post-only bid fills, the fill arrives on the account
     trades stream, userFills shows the same trade id and side, and a reduce-only IOC closes it again.
Steps 1-6 use one minimum-size order 2% away from the market (it cannot fill). Refuses to run on a real-money
exchange.
"""
from __future__ import annotations

import asyncio
import time

from . import config as cfgmod
from .envs import TEST_ENVS, EnvError, get_env
from .orders import Cancel, CancelAll, Modify, Place
from .ratelimit import SlidingWindow
from .risk import RiskManager
from .selftest import _View, _wait_local
from .txflow_exchange import cloid_of
from .txflow_signer import SignError


async def _default_factory(cfg: dict):
    from .txflow_exchange import TxFlowExchange
    from .txflow_marketdata import TxFlowFeed, TxRest, load_specs_txflow
    env = get_env(cfg["env"])
    creds = cfgmod.load_txflow_creds(cfgmod.Path(cfg["_root"]))
    cfgmod.check_creds_match(cfg, creds)
    cfgmod.install_secret_filter(creds)
    lim = SlidingWindow(cfg["limits"]["requests_per_min"])
    rest = TxRest(env.rest)
    await rest.__aenter__()
    specs = await load_specs_txflow(rest, env, ["BTC"])
    feed = TxFlowFeed(env, specs)
    ex = TxFlowExchange(env=env, creds=creds, specs=specs, feed=feed, cfg=cfg, mode="testnet", rest=rest)
    return env, rest, feed, ex, lim


async def run_txflow_selftest(cfg: dict, factory=None, *, settle_s: float = 8.0) -> int:
    if cfg["env"] not in TEST_ENVS or get_env(cfg["env"]).venue != "txflow":
        print(f"the TxFlow selftest only runs on txflow_testnet, config env is {cfg['env']!r}: refusing")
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
            print("no market data from TxFlow testnet within 30 s")
            return 2
        p = cfgmod.risk_params(cfg)
        p["max_dev_bps"] = 500.0
        risk = RiskManager(p, cfg["capital_usd"], ex.specs, cfgmod.Path(cfg["_root"]), view=_View(ex, feed),
                           clock=ex.clock)
        ex.approver = risk.approve
        ex.halt_check = risk.halted
        try:
            await ex.start()
        except SignError as e:
            print(cfgmod.scrub(f"selftest cannot start: {e}"))
            return 2
        sp = ex.specs["BTC"]
        mid = feed.books["BTC"].mid
        base_cid = int(time.time() * 1000) % 10**12 * 10
        c1, c2, c3 = base_cid + 1, base_cid + 2, base_cid + 3
        size = max(sp.min_size(mid * 0.98, buffer=1.3), sp.min_base)

        async def active():
            return {r.get("cloid"): r for r in await ex._open_orders()}

        async def until(pred, secs=settle_s):
            t0 = time.time()
            while time.time() - t0 < secs:
                if await pred():
                    return True
                await asyncio.sleep(1.0)
            return False

        async def send(op):
            await lim.acquire(1, max_wait=70)
            return await ex.submit([risk.approve(op)])

        print("1. post-only order rests")
        px0 = sp.floor_px(mid * 0.98)
        rep = await send(Place("BTC", False, px0, size, c1))
        ok("submit accepted by consensus", rep.results[0].ok, rep.results[0].detail)

        async def rests():
            return cloid_of(c1) in await active()
        ok("order visible in frontendOpenOrders", await until(rests))
        ok("orderUpdates reports it open with an oid", await _wait_local(ex, c1, "open", settle_s),
           f"(local status {getattr(ex.order(c1), 'status', None)}, oid {getattr(ex.order(c1), 'exch_id', None)})")
        oid0 = getattr(ex.order(c1), "exch_id", None)

        print("2. modify2 price (keeps the oid)")
        px1 = sp.floor_px(mid * 0.975)
        rep = await send(Modify("BTC", c1, px1, size, False))
        ok("modify accepted", rep.results[0].ok, rep.results[0].detail)

        async def price_is_new():
            o = (await active()).get(cloid_of(c1))
            return bool(o) and abs(float(o["limitPx"]) - px1) < sp.tick / 2
        ok("frontendOpenOrders shows the new price", await until(price_is_new), f"(wanted {px1})")
        row = (await active()).get(cloid_of(c1)) or {}
        ok("same oid after modify2", oid0 is not None and int(row.get("oid", -1)) == oid0,
           f"(before {oid0}, after {row.get('oid')})")

        print("3. modify2 size = new TOTAL size")
        size2 = sp.floor_sz(size * 1.5)
        rep = await send(Modify("BTC", c1, px1, size2, False))
        ok("modify (size) accepted", rep.results[0].ok, rep.results[0].detail)

        async def size_is_total():
            o = (await active()).get(cloid_of(c1))
            return bool(o) and abs(float(o["sz"]) - size2) < sp.step / 2
        got = (await active()).get(cloid_of(c1), {})
        ok("remaining size equals the requested size", await until(size_is_total),
           f"(wanted {size2}, saw {got.get('sz')})")
        rep = await send(Modify("BTC", c1, px1, size, False))           # shrink back
        await asyncio.sleep(3.0)
        row = (await active()).get(cloid_of(c1), {})
        print(f"     info: after a shrink the venue reports origSz={row.get('origSz')} sz={row.get('sz')} "
              f"filledAmount={row.get('filledAmount')} (the adapter does not rely on origSz)")

        print("4. cancelByCloid")
        rep = await send(Cancel("BTC", c1))
        ok("cancel accepted", rep.results[0].ok, rep.results[0].detail)

        async def gone():
            return cloid_of(c1) not in await active()
        ok("order gone from frontendOpenOrders", await until(gone))

        print("5. a crossing post-only order never rests or trades")
        ask = feed.books["BTC"].best_ask
        cross_px = sp.ceil_px(ask * 1.01)
        pos_before = ex.pos_units("BTC")
        await send(Place("BTC", False, cross_px, size, c2))
        await asyncio.sleep(settle_s)
        ok("crossing post-only did not rest", cloid_of(c2) not in await active())
        ok("and did not trade", abs(ex.pos_units("BTC") - pos_before) < sp.step / 2)

        print("6. CancelAll (one cancelByCloid listing every order)")
        await send(Place("BTC", False, px0, size, c3))
        await until(lambda: _in(active, cloid_of(c3)))
        await lim.acquire(1, max_wait=70)
        await ex.submit([risk.approve(CancelAll(None))])

        async def none_left():
            return not any(str(k or "").startswith("lb") for k in await active())
        ok("CancelAll removed every bot order (the kill path)", await until(none_left))

        print("7. fills path (only if the testnet book fills a joined bid within 90 s; else SKIP)")
        c4, c5 = base_cid + 4, base_cid + 5
        vol0, pos0 = ex.book.volume(), ex.pos_units("BTC")
        await send(Place("BTC", False, feed.books["BTC"].best_bid, size, c4))

        async def filled():
            return ex.book.volume() > vol0
        if await until(filled, 90.0):
            ok("the fill arrived on the account trades stream", True,
               f"(position {pos0:+.5f} -> {ex.pos_units('BTC'):+.5f})")
            await asyncio.sleep(5.0)
            uf = await ex._info({"type": "userFills", "user": ex.creds.account, "accountType": ["perp"],
                                 "startTimeMs": ex._t0_ms, "limit": 50})
            rows = (uf or {}).get("data") or []
            ours = [r for r in rows if int(r.get("tid", -1)) in ex._seen_tids]
            ok("userFills shows the same trade id, as our side (B)", bool(ours) and ours[0].get("side") == "B",
               f"({len(rows)} rows, {len(ours)} matched)")
            if ex.live_orders():
                await send(CancelAll(None))
                await asyncio.sleep(2.0)
            m = feed.books["BTC"].mid
            await send(Place("BTC", True, sp.floor_px(m * (1 - 8 / 1e4)), sp.floor_sz(abs(ex.pos_units("BTC") - pos0)),
                             c5, "ioc", True, "flatten"))

            async def flat():
                return abs(ex.pos_units("BTC") - pos0) < sp.step / 2
            ok("reduce-only IOC closed it again", await until(flat, 15.0))
        else:
            print("  [SKIP] no fill within 90 s (testnet flow is thin); run the selftest again later")
            await send(CancelAll(None))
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


async def _in(active, key) -> bool:
    return key in await active()
