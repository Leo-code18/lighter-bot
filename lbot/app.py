"""Wiring: builds feed, reference, exchange, risk and engines for a mode, and runs them.

paper    reads PUBLIC data only (no account, no keys), simulates fills against the real tape
testnet  signs and sends real orders to a TEST exchange with test credentials from .env
live     the same code against a real-money exchange; refuses unless BOTH live keys are present
"""
from __future__ import annotations

import asyncio
import json
import logging
import signal
import sys
import time
from pathlib import Path

import aiohttp

from . import awake
from . import config as cfgmod
from . import singleton
from .config import Creds, check_creds_match, check_live_gate, install_secret_filter
from .console import Console
from .engine import Engine
from .envs import Env, EnvError, get_env
from .journal import Journal
from .marketdata import LighterFeed, Rest, load_specs
from .paper import PaperExchange
from .ratelimit import SlidingWindow
from .reference import Reference, build_sources
from .risk import DayStore, RiskManager

log = logging.getLogger("lbot.app")


def setup_logging(root: Path, channel: str) -> None:
    """logs/bot-<channel>.log: one file per bot, so one bot's heartbeat can never hide another's silence
    from the supervisor."""
    logs = root / "logs"
    logs.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    h1 = logging.FileHandler(logs / f"bot-{channel}.log", encoding="utf-8")
    h1.setFormatter(fmt)
    h2 = logging.StreamHandler(sys.stderr if sys.stderr else None)
    h2.setFormatter(fmt)
    rl = logging.getLogger()
    rl.handlers.clear()
    rl.setLevel(logging.INFO)
    rl.addHandler(h1)
    if sys.stderr is not None:
        rl.addHandler(h2)
    logging.getLogger("websockets").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)


class App:
    def __init__(self, cfg: dict, mode: str, live_flag: bool):
        self.cfg = cfg
        self.mode = mode
        self.live_flag = live_flag
        self.root = Path(cfg["_root"])
        self.channel = cfgmod.channel_name(cfg, mode)
        self.engines: dict[str, Engine] = {}
        self.journal: Journal = Journal(self.root / "logs" / mode, prefix="app")
        self.feed: LighterFeed | None = None
        self.ref: Reference | None = None
        self.tasks: list[asyncio.Task] = []
        self.stop_event = asyncio.Event()
        self.creds: Creds | None = None
        self.extra_stoppers: list = []
        self.exit_code = 0

    # ------------------------------------------------------------------ build
    def _reference(self) -> Reference:
        r = self.cfg["ref"]
        return Reference(r["sources"], r["max_age_s"], r["max_div_bps"], r["basis_tau_s"], r["basis_max_bps"],
                         mode=r.get("mode", "first"))

    async def build(self) -> None:
        cfg, mode = self.cfg, self.mode
        env = get_env(cfg["env"])
        check_live_gate(cfg, mode, self.live_flag)          # raises unless the right keys are present
        if mode != "paper" and cfg["limits"].get("tier") == "premium" and not cfg["limits"].get("premium_confirmed"):
            raise EnvError("limits.tier premium raises the request budget past Standard's 60/min: only on an "
                           "account that IS Premium. Set limits.premium_confirmed: true after checking it")
        if mode != "paper":
            self.creds = (cfgmod.load_txflow_creds(self.root) if env.venue == "txflow"
                          else cfgmod.load_creds(self.root))
            check_creds_match(cfg, self.creds)
            install_secret_filter(self.creds)
        else:
            install_secret_filter(None)
        # paper bots send nothing, so one per data source may run side by side; testnet/live: one per machine
        tag = cfg["paper"].get("tag")
        mutex = singleton.BOT[mode] + ((f"-{cfg['env']}" + (f"-{tag}" if tag else "")) if mode == "paper" else "")
        if not singleton.acquire(mutex, fail_closed=(mode != "paper")):
            raise EnvError(f"another {mode} bot is already running on this machine (named mutex held)")
        # the delta-neutral pair bot also trades TxFlow (its mutex: dn_app.DN_BOT); two bots on one TxFlow
        # account would cancel each other's orders as orphans and adopt each other's positions
        if mode != "paper" and env.venue == "txflow" and singleton.held_elsewhere(f"Global\\lbot-dn-{mode}-bot"):
            raise EnvError(f"the delta-neutral pair bot is running in {mode} mode: one bot per TxFlow account")
        readonly = bool(mode == "paper" and cfg["paper"]["readonly_ws"])
        if env.venue == "txflow":
            from .txflow_marketdata import TxFlowFeed, TxRest, load_specs_txflow
            async with TxRest(env.rest) as rest:
                specs = await load_specs_txflow(rest, env, cfg["markets"])
            self.specs = specs
            self.feed = TxFlowFeed(env, specs)
        else:
            async with Rest(env.rest) as rest:
                specs = await load_specs(rest, env, cfg["markets"], allow_spot=(mode == "paper"))
            self.specs = specs
            self.feed = LighterFeed(env, specs, readonly=readonly)
        self.ref = self._reference()
        self.sources = build_sources(self.ref, cfg["ref"], cfg["markets"])
        if mode == "paper":
            self._build_paper(env)
        else:
            await self._build_exchange(env)

    @property
    def paper_dir(self) -> Path:
        env, tag = self.cfg["env"], self.cfg["paper"].get("tag")
        if tag:
            return self.root / "logs" / f"paper-{env}-{tag}"
        return self.root / "logs" / ("paper" if env == "rh" else f"paper-{env}")

    def _build_paper(self, env: Env) -> None:
        cfg = self.cfg
        pc = cfg["paper"]
        lat_p = (pc["latency_place_ms"] if pc["latency_place_ms"] is not None else env.maker_delay_ms + 100) / 1000
        lat_c = (pc["latency_cancel_ms"] if pc["latency_cancel_ms"] is not None else env.cancel_delay_ms + 100) / 1000
        lat_t = (env.taker_delay_ms + 100) / 1000
        variants = pc["variants"] or [{"name": "base"}]
        for i, v in enumerate(variants):
            name = v.get("name", f"v{i}")
            maker_fee = pc["fee_bps"] if pc.get("fee_bps") is not None else env.maker_fee_bps
            taker_fee = pc["taker_fee_bps"] if pc.get("taker_fee_bps") is not None else env.taker_fee_bps
            ex = PaperExchange(self.feed, self.specs, cfg["capital_usd"], lat_p, lat_c, maker_fee,
                               latency_taker_s=lat_t, taker_fee_bps=taker_fee,
                               modify_keeps_queue=(env.venue == "txflow"))
            risk = RiskManager(cfgmod.risk_params(cfg, v), cfg["capital_usd"], self.specs, self.root)
            j = Journal(self.paper_dir, prefix=name)
            lim = SlidingWindow(cfg["limits"]["requests_per_min"])
            eng = Engine(name=name, cfg=cfg, mode="paper", specs=self.specs, feed=self.feed, ref=self.ref,
                         exchange=ex, risk=risk, journal=j, limiter=lim, variant=v, observe_ref=(i == 0))
            self.feed.on_trades.append(ex.on_trades)
            self.feed.on_book.append(ex.on_book)
            self.engines[name] = eng
            j.write("start", engine=name, mode="paper", env=env.name, variant=v, markets=list(self.specs),
                    capital=cfg["capital_usd"], lat_place=lat_p, lat_cancel=lat_c, maker_fee_bps=maker_fee,
                    taker_fee_bps=taker_fee)

    async def _build_exchange(self, env: Env) -> None:
        if env.venue == "txflow":
            return await self._build_txflow_exchange(env)
        from .lighter_exchange import LighterExchange          # lazy: paper never imports the SDK
        from .signer_port import SignError
        cfg = self.cfg
        lim = SlidingWindow(cfg["limits"]["requests_per_min"])
        rest = Rest(env.rest, limiter=lim)
        await rest.__aenter__()
        self.extra_stoppers.append(rest.close)
        # live_ok is True only here, on the live path, after check_live_gate passed in build()
        ex = LighterExchange(env=env, creds=self.creds, specs=self.specs, feed=self.feed, rest=rest,
                             limiter=lim, cfg=cfg, mode=self.mode, live_ok=(self.mode == "live"))
        day = DayStore(self.root / "state" /
                       f"day-{self.mode}-{env.name}-{self.creds.account_index}.json")
        risk = RiskManager(cfgmod.risk_params(cfg), cfg["capital_usd"], self.specs, self.root, day_store=day)
        ex.approver = risk.approve            # wired BEFORE start(): orphan cancels at startup need the gate
        ex.halt_check = risk.halted           # and every send re-checks halts at the last moment
        self.extra_stoppers.append(ex.stop)
        try:
            await ex.start()
        except SignError as e:                                 # wrong key / env / account: not retryable
            raise EnvError(str(e)) from None
        j = Journal(self.root / "logs" / self.mode, prefix="main")
        eng = Engine(name="main", cfg=cfg, mode=self.mode, specs=self.specs, feed=self.feed, ref=self.ref,
                     exchange=ex, risk=risk, journal=j, limiter=lim)
        self.engines["main"] = eng
        j.write("start", engine="main", mode=self.mode, env=env.name, markets=list(self.specs),
                capital=cfg["capital_usd"], account=self.creds.account_index, api_key_index=self.creds.api_key_index)

    async def _build_txflow_exchange(self, env: Env) -> None:
        from .txflow_exchange import TxFlowExchange
        from .txflow_signer import SignError
        cfg = self.cfg
        lim = SlidingWindow(cfg["limits"]["requests_per_min"])
        # live_ok is True only here, on the live path, after check_live_gate passed in build()
        ex = TxFlowExchange(env=env, creds=self.creds, specs=self.specs, feed=self.feed, cfg=cfg, mode=self.mode,
                            live_ok=(self.mode == "live"))
        acct = self.creds.account
        day = DayStore(self.root / "state" / f"day-{self.mode}-{env.name}-{acct[:8]}{acct[-4:]}.json")
        risk = RiskManager(cfgmod.risk_params(cfg), cfg["capital_usd"], self.specs, self.root, day_store=day)
        ex.approver = risk.approve            # wired BEFORE start(): orphan cancels at startup need the gate
        ex.halt_check = risk.halted
        self.extra_stoppers.append(ex.stop)
        try:
            await ex.start()
        except SignError as e:                                 # wrong agent / account / eligibility
            raise EnvError(str(e)) from None
        j = Journal(self.root / "logs" / self.mode, prefix="main")
        eng = Engine(name="main", cfg=cfg, mode=self.mode, specs=self.specs, feed=self.feed, ref=self.ref,
                     exchange=ex, risk=risk, journal=j, limiter=lim)
        self.engines["main"] = eng
        j.write("start", engine="main", mode=self.mode, env=env.name, markets=list(self.specs),
                capital=cfg["capital_usd"], account=f"{acct[:6]}...{acct[-4:]}",
                agent=f"{ex.agent_address[:6]}...{ex.agent_address[-4:]}",
                permission_reference=(cfg.get("txflow") or {}).get("permission_reference") or None)

    # ------------------------------------------------------------------ run
    async def run(self, hours: float | None = None) -> None:
        await self.build()
        awake.hold()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop_event.set)
            except (NotImplementedError, RuntimeError):
                pass
        self.tasks = [asyncio.create_task(self.feed.run(), name="feed")]
        self.tasks += [asyncio.create_task(s.run(), name=f"ref-{s.name}") for s in self.sources]
        if not await self.feed.wait_ready(40.0):
            # 12 Dec audit 3, super-1 (as in dn_app): a transient data outage is exit 1, which the supervisor
            # retries, not EnvError/exit 2 ("config/key problem", the supervisor stops for good); clean shutdown first
            msg = "order books did not arrive within 40 s (network?): exit 1, the supervisor will retry"
            log.error("%s", msg)
            print(msg, file=sys.stderr)
            self.exit_code = 1
            await self.shutdown()
            return
        log.info("market data ready for %s on %s (%s)", list(self.specs), self.cfg["env"], self.mode)
        for eng in self.engines.values():
            self.tasks.append(asyncio.create_task(eng.run(), name=f"engine-{eng.name}"))
        self.tasks.append(asyncio.create_task(Console().run(self), name="console"))
        self.tasks.append(asyncio.create_task(self._heartbeat(), name="heartbeat"))
        if self.mode == "paper":
            self.tasks.append(asyncio.create_task(self._paper_report_loop(), name="report"))
            if self.cfg["paper"].get("lpp_markets"):
                self.tasks.append(asyncio.create_task(self._lpp_loop(), name="lpp"))
        # 12 Dec audit 3, super-4: an explicit --hours 0 (or less) means "end now", not "no end"; absent is no end
        deadline = time.time() + hours * 3600 if hours is not None else None
        try:
            while not self.stop_event.is_set():
                await asyncio.sleep(0.5)
                if deadline and time.time() >= deadline:
                    log.info("requested run length reached; stopping")
                    break
                if any(t.done() and t.get_name().startswith(("feed", "engine")) for t in self.tasks):
                    bad = [t for t in self.tasks if t.done() and t.get_name().startswith(("feed", "engine"))]
                    for t in bad:
                        log.error("task %s ended: %r", t.get_name(), t.exception() if not t.cancelled() else "cancelled")
                    self.exit_code = 1                      # abnormal: the supervisor restarts us
                    break
        finally:
            await self.shutdown()

    async def _heartbeat(self) -> None:
        """One status line to bot.log every 30 s (the supervisor watches this file's mtime)."""
        while True:
            await asyncio.sleep(30)
            for e in self.engines.values():
                log.info(e.status_line())

    async def _lpp_loop(self) -> None:
        """Lighter's Liquidity Partner Program pays for resting orders seen at random snapshots, about once a
        minute, weighted by an exponential distance-from-touch multiplier it does not publish. Journal, at
        random 40-80 s intervals, the real book (top 25 levels a side) and each variant's resting orders, so
        tools/lit_report.py can estimate the share under several decay constants."""
        import random
        rnd = random.Random()
        while True:
            await asyncio.sleep(rnd.uniform(40.0, 80.0))
            try:
                self.lpp_snapshot()
            except Exception:  # noqa: BLE001 - a bad snapshot must not end the snapshots
                log.exception("lpp snapshot failed")

    def lpp_snapshot(self) -> int:
        """One LPP snapshot per configured market into every engine's journal; returns how many were written."""
        n = 0
        for sym in self.cfg["paper"]["lpp_markets"]:
            bk = self.feed.books.get(sym)
            if bk is None or not bk.ready:
                continue
            sp = bk.spec
            bids = [[sp.px_f(p), sp.sz_f(s)] for p, s in sorted(bk.bids.items(), reverse=True)[:25]]
            asks = [[sp.px_f(p), sp.sz_f(s)] for p, s in sorted(bk.asks.items())[:25]]
            now = self.feed.clock()
            for e in self.engines.values():
                ours = [[o.is_ask, o.price, o.size] for o in e.live_orders(sym)
                        if o.status == "open" and getattr(o, "active_at", 0.0) <= now]
                e.journal.write("lpp_snap", sym=sym, bids=bids, asks=asks, ours=ours, engine=e.name)
                n += 1
        return n

    async def _paper_report_loop(self) -> None:
        from .report import write_paper_summary
        while True:
            await asyncio.sleep(60)
            try:
                write_paper_summary(self)
            except Exception:  # noqa: BLE001
                log.exception("paper summary failed")

    async def shutdown(self) -> None:
        log.info("shutting down")
        awake.release()
        for e in self.engines.values():
            e.request_stop()
        for e in self.engines.values():
            try:
                await e.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("engine shutdown")
        if self.feed:
            self.feed.stop()
        for s in getattr(self, "sources", []):
            s.stop()
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        for fn in self.extra_stoppers:
            try:
                r = fn()
                if asyncio.iscoroutine(r):
                    await r
            except Exception:  # noqa: BLE001
                log.exception("stopper")
        if self.mode == "paper":
            try:
                from .report import write_paper_summary
                write_paper_summary(self, final=True)
            except Exception:  # noqa: BLE001
                log.exception("final paper summary failed")
        for e in self.engines.values():
            e.journal.close()
        self.journal.close()
