"""Wiring for the delta-neutral pair: feeds, specs, order venues and gates for both legs, the funding poller,
the controller, the console channel, and a clean shutdown.

paper    public data from BOTH venues, simulated fills (maker orders filled only by real trades on that venue;
         IOCs walk the real book after the venue's taker delay). Nothing is sent anywhere.
testnet  TxFlow testnet + the hedge venue's testnet (rh_testnet | hl_testnet) with test keys from .env
live     real money on both venues; refused unless every key of check_pair_gate is present

The hedge venue is Lighter on Robinhood Chain (dn.hedge_env rh) by default; Hyperliquid (hl) is a fallback.

Keys: the bot holds TRADING keys only, and never moves funds (it has no code that signs a withdrawal or a
transfer; tests/test_dn_lighter.py checks the source). TxFlow: an approveAgent agent key, which cannot withdraw
(TxFlow docs); the adapter refuses an agent that does not trade for the configured account. Lighter: an API key
(index 4..254, not 157 on RH). Lighter has no trade-only key scope: an API key can sign a SECURE withdrawal, which
only ever pays out to the account's own L1 wallet. So the bot refuses to start unless that wallet is the one in
dn.hedge_l1_address, and refuses any .env that carries a wallet (L1) key or seed phrase at all. The console's
`paper-transfer` is not an exception: it changes the SIMULATED balances of the two paper accounts, in paper mode
only, to rehearse a move the owner makes by hand.

One pair bot per mode per machine. A testnet/live pair bot also refuses to start while the market maker
(lbot run) holds its own testnet/live mutex: two bots on one account could trade with each other.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import signal
import sys
import time
from pathlib import Path

from dotenv import dotenv_values

from . import awake, singleton
from . import config as core
from .console import Console
from .envs import EnvError, get_env
from .hyperliquid import HlFeed, HlRest, get_hl_env, load_specs_hl
from .journal import Journal
from .marketdata import LighterFeed, Rest, load_specs
from .orders import Fill, LiveOrder
from .paper import PaperExchange, parse_account
from .ratelimit import SlidingWindow
from .risk import DayStore, RiskManager
from .strategies import dn_config as dncfg
from .strategies.delta_neutral import HEDGE, TX, FundingBook, Leg, PairController
from .strategies.dn_risk import LegRisk

log = logging.getLogger("lbot.dn.app")

DN_BOT = {m: f"Global\\lbot-dn-{m}-bot" for m in core.MODES}
DN_SUPERVISOR = {m: f"Global\\lbot-dn-{m}-supervisor" for m in core.MODES}
# .env names that would mean a WALLET key (one that can move funds anywhere) sits next to the bot
WALLET_KEY = re.compile(r"^(PRIVATE_?KEY|PK)$|(ETH|EVM|L1|WALLET|MASTER|OWNER|ACCOUNT)_?(PRIVATE_?KEY|PK|SECRET|KEY)"
                        r"|MNEMONIC|SEED_?PHRASE|^SEED$", re.I)


class DnPaperExchange(PaperExchange):
    """PaperExchange with a maintenance margin per market (Lighter-RH: 1.2% BTC/ETH, 2.4% SOL), so the paper
    liquidation distance matches the venue's cross-margin rule: (equity - sum mmr_i x notional_i) / notional.

    eat_s > 0: an IOC's fills leave the mirrored levels they took short by that size for eat_s seconds, so the
    next slice cannot take the same quotes again (the real book would show them gone; the mirror never shows our
    own fills; audit 8, L5a). 0 keeps the core paper fill (the TxFlow pair runs)."""

    def __init__(self, *a, mmr_by_sym: dict[str, float], eat_s: float = 0.0, **kw):
        super().__init__(*a, mmr=max(mmr_by_sym.values()), **kw)
        self.mmr_by_sym = mmr_by_sym
        self.eat_s = eat_s
        self._eaten: dict[str, dict[tuple[bool, int], tuple[float, float]]] = {}   # sym -> (ask side, px) -> (u, at)

    def _liq_marks(self) -> dict[str, float]:
        return self.marks()

    def liq_distance_pct(self, sym: str) -> float | None:
        marks = self._liq_marks()
        mark, pos = marks.get(sym), self.book.size(sym)
        eq = self.capital + self.book.net_pnl(marks) + self.funding_offset   # 13 Dec audit, acct-2: funding paid
        if not pos or not mark:
            return None
        mm = sum(abs(p.size) * marks.get(s, 0.0) * self.mmr_by_sym.get(s, self.mmr) for s, p in self.book.pos.items())
        return max(0.0, min(100.0, (eq - mm) / (abs(pos) * mark) * 100.0))

    def _activate_ioc(self, o: LiveOrder, now: float) -> None:
        if not self.eat_s:
            return super()._activate_ioc(o, now)
        sp, bk = self.specs[o.symbol], self.feed.books[o.symbol]
        eaten = self._eaten.setdefault(o.symbol, {})
        for k in [k for k, (_, at) in eaten.items() if now - at > self.eat_s]:
            del eaten[k]
        # 12 Dec audit 3, papersim-1: a reduce-only IOC takes at most the position at arrival (none from flat); the
        # venue drops the rest. Only what is taken is eaten from the mirror.
        left, got, cost = self._ro_cap(o, o.size), 0.0, 0.0
        if bk.ready:
            levels = sorted(bk.bids.items(), reverse=True) if o.is_ask else sorted(bk.asks.items())
            for p, sz in levels:
                px = sp.px_f(p)
                if left <= sp.step / 2 or (px < o.price - 1e-12 if o.is_ask else px > o.price + 1e-12):
                    break
                k = (not o.is_ask, p)                            # the side taken: asks for a buy
                done = eaten.get(k, (0.0, now))[0]
                take = min(left, sp.sz_f(sz) - done)
                if take <= 0:
                    continue
                eaten[k] = (done + take, now)
                got += take
                cost += take * px
                left -= take
        del self.orders[o.cid]
        if got > 0:
            f = Fill(o.symbol, o.is_ask, cost / got, sp.floor_sz(got) or got, now, o.cid,
                     fee_usd=cost * self.taker_fee_bps / 1e4, maker=False, mid=bk.mid)
            self.book.apply(f)
            self.fills.append(f)
            if self.on_fill:
                self.on_fill(f)
        if self.on_order_event:
            self.on_order_event("ioc-done", o, f"filled {got:.6f} of {o.size:.6f}")


class DydxPaperExchange(DnPaperExchange):
    """dYdX margins on its oracle price, not on its book (which carries the premium): the paper liquidation
    distance takes, per position, the worse of the book mid and the last polled oracle (a short: the higher;
    audit 8, L5b). Equity and P&L stay on the book mid, where the position would be closed."""

    def _liq_marks(self) -> dict[str, float]:
        marks = self.marks()
        for s, ps in self.book.pos.items():
            o = getattr(self.feed, "oracle", {}).get(s)
            if o and s in marks and ps.size and self.clock() - o[1] < 300:
                marks[s] = max(marks[s], o[0]) if ps.size < 0 else min(marks[s], o[0])
        return marks


PAPER_EAT_S = 30.0          # paper: how long a taken quote stays taken in the mirror (DnPaperExchange); paper.eat_s
#                             overrides it. 12 Dec audit, paper-4: on for every pair venue now, not only dYdX
# Settled hourly funding of two Lighter exchanges (_settled_loop): first read this long after the change of hour,
# then every RETRY until the hour's record is there on both, for at most GIVE_UP
SETTLED_DELAY_S = 20.0
SETTLED_RETRY_S = 30.0
SETTLED_GIVE_UP_S = 1500.0
SETTLED_PAUSE_S = 0.5       # between two reads of the public history endpoint
TRADING_KEYS = {"LIGHTER_API_PRIVATE_KEY", "TXFLOW_AGENT_PRIVATE_KEY", "HL_AGENT_PRIVATE_KEY"}
RAW_KEY = re.compile(r"^(0x)?[0-9a-f]{64}$", re.I)
PHRASE = re.compile(r"^([a-z]+\s+){11,}[a-z]+$")


def paper_resume_check(path: Path, cfg: dict, now: float, fresh: bool = False) -> str | None:
    """paper.resume: None when the paper run saved at `path` goes on, else the reason a fresh run starts. Read
    here, before anything is built, so that a file which cannot be used is set aside whole and the controller
    never restores half of it."""
    if fresh:
        return "a fresh run was asked for (--fresh)"
    if not path.exists():
        return "no saved run"
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        for name in (TX, HEDGE):
            leg = d["paper"]["legs"][name]
            parse_account(leg["account"])
            if not math.isfinite(float(leg.get("funding_paid", 0.0))):
                raise ValueError(name)
        deadline = (d.get("run") or {}).get("deadline")
        deadline = None if deadline is None else float(deadline)
        key = d.get("run_key")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "the saved run could not be read"
    if key != dncfg.paper_run_key(cfg):
        return "the config's markets, opening balances or exchanges changed"
    if deadline is not None and now >= deadline:
        return "the saved run's end time has passed"
    return None


def check_no_wallet_key(root: Path) -> None:
    """The bot must never sit next to a key that can move funds: refuse a .env with a wallet key or seed, by
    name, or by value (a raw 32-byte key or a 12+ word phrase under any name the bot does not use; audit 5, L4)."""
    vals = dotenv_values(root / ".env")
    names = [k for k, v in vals.items() if WALLET_KEY.search(k or "") or (
        k not in TRADING_KEYS and (RAW_KEY.match((v or "").strip())
                                   or PHRASE.match(re.sub(r"[,;\s]+", " ", (v or "")).strip().lower())))]
    if names:
        raise EnvError(f".env carries {', '.join(sorted(names))}: the bot takes trading keys only (TxFlow agent "
                       "key, Lighter API key). Remove wallet keys and seed phrases from this machine's bot folder")


class DnApp:
    def __init__(self, cfg: dict, mode: str, live_flag: bool):
        self.cfg = cfg
        self.mode = mode
        self.live_flag = live_flag
        self.root = Path(cfg["_root"])
        self.channel = dncfg.channel(mode, cfg)
        self.journal = Journal(self.root / "logs" / self.channel, prefix="dn")
        self.tasks: list[asyncio.Task] = []
        self.stop_event = asyncio.Event()
        self.extra_stoppers: list = []
        self.ctl: PairController | None = None
        self.fb: FundingBook | None = None
        self.exit_code = 0
        self.engines: dict = {}                 # core Console compatibility (unused)
        # (leg, market) -> (id of the last stats dict, when it was first seen). Keyed by leg as well since the
        # 12 Dec audit (funding-2): a Lighter primary and a Lighter hedge share market names, and one shared entry
        # per market would let the two feeds overwrite each other and both be re-stamped as fresh.
        self._stats_seen: dict[tuple[str, str], tuple[tuple, float]] = {}
        self.hours: float | None = None         # `run --hours`
        self.fresh = False                      # `run --fresh`: paper.resume starts a new run whatever is saved
        self.fresh_why: str | None = None       # paper.resume: why this start did not continue a saved run

    # ------------------------------------------------------------------ build
    async def build(self) -> None:
        cfg, mode = self.cfg, self.mode
        dncfg.check_pair_gate(cfg, mode, self.live_flag)
        self.venue = dncfg.hedge_venue(cfg)
        tx_env = get_env(cfg["env"])
        tx_creds = h_creds = None
        if mode != "paper":
            check_no_wallet_key(self.root)
            tx_creds = core.load_txflow_creds(self.root)
            if tx_creds.env != cfg["env"]:
                raise EnvError(f".env TXFLOW_ENV={tx_creds.env!r} but config env is {cfg['env']!r}")
            h_creds = self._hedge_creds()
        core.install_secret_filter(tx_creds)            # registers the TxFlow agent key too (paper: none)
        if h_creds is not None and self.venue == "lighter":
            core.install_secret_filter(h_creds)         # the Lighter API key
        elif h_creds is not None:
            h_creds.register_secret()                   # the Hyperliquid agent key
        mutex = DN_BOT[mode] + (self.channel[len("dn-paper"):] if mode == "paper" else "")
        if not singleton.acquire(mutex, fail_closed=(mode != "paper")):
            raise EnvError(f"another {self.channel} pair bot is already running on this machine (named mutex held)")
        # take our own mutex FIRST, then look for the market maker's (it does the same with ours): whatever order
        # the two bots start in, at least one of them sees the other
        if mode != "paper" and singleton.held_elsewhere(singleton.BOT[mode]):
            raise EnvError(f"the market maker's {mode} bot is running: one bot per account (self-matching risk)")
        acct = "paper" if mode == "paper" else tx_creds.account[-8:]
        # paper positions start flat every run, so a paper run keeps no plan, day or tuning state between runs:
        # unless paper.resume is on, when the simulated accounts are saved with the plan and a restart continues
        keep = mode != "paper" or bool(cfg["paper"].get("resume"))
        sdir = self.root / "state"
        state = sdir / f"{self.channel}-{cfg['env']}-{acct}.json" if keep else None
        tuning = sdir / f"{self.channel}-tuning-{acct}.json" if keep else None
        day = sdir / f"{self.channel}-day-{cfg['env']}-{acct}.json" if keep else None
        if mode == "paper" and keep:
            # 12 Dec audit 3, super-2: decided BEFORE the network spec loads below (a start that died there used up
            # the supervisor's --fresh and the restart continued the old run), and AFTER our own mutex (a second copy
            # that refuses to start must never set the running bot's files aside)
            self.fresh_why = paper_resume_check(state, cfg, time.time(), self.fresh)
            if self.fresh_why is not None:               # a fresh run: nothing of the old one may leak into it
                for p in (state, tuning, day):
                    if p.exists():
                        p.replace(p.with_name(p.name + ".prev"))

        self.primary = dncfg.primary_venue(cfg)
        mmr_primary = float(cfg["dn"]["mmr"].get("primary", cfg["dn"]["mmr"]["txflow"]))
        tx_mmr = {s: mmr_primary for s in cfg["markets"]}
        if self.primary == "dydx":                      # dYdX v4 primary leg: public data, paper fills (no adapter)
            from .dydx import DydxFeed, DydxRest, get_dydx_env, load_specs_dydx
            self.denv = get_dydx_env(cfg["dn"]["primary_env"])
            async with DydxRest(self.denv) as rest:
                tx_specs, dmeta = await load_specs_dydx(rest, cfg["markets"])
            tx_max = {s: m["max_leverage"] for s, m in dmeta.items()}
            tx_mmr = {s: m["mmf"] for s, m in dmeta.items()}
        elif self.primary == "lighter":
            # an account on a Lighter exchange (paper only): the hedge leg's OTHER exchange (Robinhood Chain against
            # Core, each with its own markets, limits and margin), or a second account on the hedge leg's own
            tx_specs, tx_max, tx_mmr = await self._lighter_specs(cfg["dn"]["primary_env"], mmr_primary)
        else:
            from .txflow_marketdata import TxFlowFeed, TxRest, load_specs_txflow
            async with TxRest(tx_env.rest) as rest:
                tx_specs = await load_specs_txflow(rest, tx_env, cfg["markets"])
                meta = await rest.info({"type": "perpMeta", "includeDelisted": False})
            tx_max = {u.get("baseCurrency"): float(u.get("maxLeverage") or 0) for u in meta.get("universe", [])
                      if str(u.get("name", "")).endswith("-USDC")}
        dncfg.check_venue_leverage(cfg, TX, tx_max)
        h_specs, h_max, h_mmr = await self._hedge_specs()
        dncfg.check_venue_leverage(cfg, HEDGE, h_max)
        dl = cfg["dn"]["deleverage"]
        for leg, mm in ((HEDGE, h_mmr), (TX, tx_mmr)):  # each venue's own maintenance per market (audit 5, L8)
            for s, m in mm.items():
                room = (1.0 / dncfg.leverage(cfg, leg) - m) * 100.0
                if room < dl["min_pct"] * dl["entry_headroom"]:
                    raise EnvError(f"dn.leverage.{leg} leaves {room:.1f}% to liquidation on {s} at full size "
                                   f"(maintenance {m * 100:.1f}%), under the entry floor "
                                   f"{dl['min_pct'] * dl['entry_headroom']:.1f}%")
        idle = max(60.0, 2.0 * float(cfg["dn"]["outage"]["feed_silent_s"]))    # never before the outage rule (L4)
        if self.primary == "dydx":
            self.tx_feed = DydxFeed(self.denv, tx_specs, idle_s=idle)
        elif self.primary == "lighter":
            self.tx_feed = LighterFeed(get_env(cfg["dn"]["primary_env"]), tx_specs, readonly=True)
        else:
            self.tx_feed = TxFlowFeed(tx_env, tx_specs)
        self.hl_feed = self._hedge_feed(h_specs)
        cap = cfg["capital_usd"]                        # TxFlow collateral
        hl_cap = cfg["dn"]["hedge_capital_usd"]         # hedge-venue collateral
        self.hl_limiter = (SlidingWindow(int(cfg["dn"]["hedge_limits"]["requests_per_min"]))
                           if self.venue == "lighter" else None)
        # a Lighter primary leg is its own account with its own 60 requests a minute (Standard tier)
        self.tx_limiter = (SlidingWindow(int(cfg["dn"]["hedge_limits"]["requests_per_min"]))
                           if self.primary == "lighter" else None)
        if mode == "paper" and self.primary == "dydx":
            lat = (self.denv.block_ms + 200) / 1000          # an order reaches dYdX's book in about one block
            tx_ex = DydxPaperExchange(self.tx_feed, tx_specs, cap, lat, lat, self.denv.maker_fee_bps,
                                      latency_taker_s=lat, taker_fee_bps=self.denv.taker_fee_bps, mmr_by_sym=tx_mmr,
                                      eat_s=self._eat_s())
        if mode == "paper" and self.primary == "lighter":    # that exchange's own delays; Standard tier, 0/0 fees
            tx_ex = self._lighter_paper(cfg["dn"]["primary_env"], self.tx_feed, tx_specs, cap, tx_mmr,
                                        dncfg.HEDGE_FEES["lighter"])
        if mode == "paper":
            if self.primary == "txflow":
                # 12 Dec audit, paper-4: a DnPaperExchange for eat_s. One mmr for every market gives the same
                # liquidation distance as the core PaperExchange's single mmr
                tx_mmr1 = float(cfg["dn"]["mmr"]["txflow"])
                tx_ex = DnPaperExchange(self.tx_feed, tx_specs, cap, (tx_env.maker_delay_ms + 100) / 1000,
                                        (tx_env.cancel_delay_ms + 100) / 1000, tx_env.maker_fee_bps,
                                        latency_taker_s=(tx_env.taker_delay_ms + 100) / 1000,
                                        taker_fee_bps=tx_env.taker_fee_bps, modify_keeps_queue=True,
                                        mmr_by_sym={s: tx_mmr1 for s in tx_specs}, eat_s=self._eat_s())
            hl_ex = self._hedge_paper(h_specs, hl_cap, h_mmr)
            self.tx_feed.on_trades.append(tx_ex.on_trades)
            self.tx_feed.on_book.append(tx_ex.on_book)
            self.hl_feed.on_trades.append(hl_ex.on_trades)        # maker hedges fill on the venue's real trades
            self.hl_feed.on_book.append(hl_ex.on_book)
        else:
            tx_ex = await self._txflow_exchange(tx_env, tx_creds, tx_specs, tx_max)
            hl_ex = await self._hedge_exchange(h_creds, h_specs, h_max)
        tx_risk = LegRisk(dncfg.leg_risk_params(cfg, TX), cap, tx_specs, self.root, leg=TX, dn=cfg["dn"])
        hl_risk = LegRisk(dncfg.leg_risk_params(cfg, HEDGE), hl_cap, h_specs, self.root, leg=HEDGE, dn=cfg["dn"])
        pair = RiskManager(dncfg.leg_risk_params(cfg), cap + hl_cap, tx_specs, self.root, day_store=DayStore(day))
        for ex, r in ((tx_ex, tx_risk), (hl_ex, hl_risk)):
            if mode != "paper" and not (hasattr(ex, "approver") and hasattr(ex, "halt_check")):
                raise EnvError(f"{type(ex).__name__} has no approver/halt_check hooks: refusing to trade through it")
            if hasattr(ex, "approver"):
                ex.approver = r.approve            # wired BEFORE start(): startup orphan cancels pass the gate too
                # the hedge adapter re-checks halts before sending and passes only reduce-only orders: there, only
                # STOP may stop a hedge (the gate vetoes everything else under a halt; audit 5, M1)
                ex.halt_check = r.stop_halt if r is hl_risk else r.halted
        if mode != "paper":
            for ex in (tx_ex, hl_ex):
                self.extra_stoppers.append(ex.stop)
                await ex.start()
            await self._check_keys(tx_ex, tx_creds, hl_ex, h_creds)
        self.fb = FundingBook(cfg["dn"]["carry"]["tau_h"], time.time, cfg["dn"]["carry"].get("exit_tau_h"))
        tx_leg = Leg(TX, tx_ex, self.tx_feed, tx_specs, tx_risk, paper=(mode == "paper"), mmr=tx_mmr,
                     venue=self.primary, limiter=self.tx_limiter)
        hl_leg = Leg(HEDGE, hl_ex, self.hl_feed, h_specs, hl_risk, paper=(mode == "paper"), mmr=h_mmr,
                     venue=self.venue, limiter=self.hl_limiter)
        h_acct = None if h_creds is None else (str(h_creds.account_index) if self.venue == "lighter"
                                               else h_creds.account)
        def controller() -> PairController:
            return PairController(cfg, mode, tx_leg, hl_leg, self.journal, pair, self.fb, state_path=state,
                                  tuning_path=tuning, account=None if mode == "paper" else tx_creds.account,
                                  hedge_account=h_acct, volguard=self._volguard())

        self.ctl = controller()
        if mode == "paper" and keep and self.ctl.load_error:
            # the saved run passed the check above and still did not load: never trade on half of it. Both paper
            # accounts go back to their opening balances and the run starts fresh (testnet and live stay PAUSED on
            # an unreadable state file, as before: there the venues hold the truth and a human looks first)
            log.error("the saved paper run could not be loaded: it is set aside (.prev) and a fresh run starts")
            for p in (state, tuning, day):
                if p.exists():
                    p.replace(p.with_name(p.name + ".prev"))
            for leg, opening in ((tx_leg, cap), (hl_leg, hl_cap)):
                leg.exchange.restore({"capital": opening, "pos": {}})
                leg.funding_paid = 0.0
            pair.paused = None
            self.fresh_why = "the saved run could not be loaded"
            self.ctl = controller()
        run = self._paper_run(time.time())
        if mode != "paper":
            self.tx_feed.on_trades.append(self.ctl.on_tape)       # loop 3: a self-trade on the tape pauses the bot
            if self.venue == "lighter":
                self.hl_feed.on_trades.append(self.ctl.on_tape_hedge)
        self.journal.write("start", **run,
                           mode=mode, env=cfg["dn"].get("primary_env") or cfg["env"], primary=self.primary,
                           hedge_env=cfg["dn"]["hedge_env"], hedge_venue=self.venue,
                           same_book=dncfg.same_book(cfg), markets=cfg["markets"], capital_txflow=cap, capital_hedge=hl_cap,
                           leverage={"primary": dncfg.leverage(cfg, TX), "hedge": dncfg.leverage(cfg, HEDGE)},
                           notional=dncfg.pair_notional(cfg),
                           hedge_mmr=h_mmr, hedge_mode=cfg["dn"]["hedge"]["mode"], turnover=cfg["dn"]["turnover"],
                           alloc=cfg["dn"]["alloc"]["mode"], tuning=cfg["dn"]["tuning"]["enabled"],
                           activity_weekly_usd=cfg["dn"]["activity"]["weekly_usd"], config=cfg.get("_path"),
                           tx_account=None if mode == "paper" else tx_creds.account,      # one-account check
                           hl_account=h_acct)

    def _paper_run(self, now: float) -> dict:
        """paper.resume: this run's start and end time, saved with the accounts. A run that continues keeps the
        end time it was started with, whatever --hours says on this start; a fresh one ends --hours from now.
        Returns what the journal's start record says about it (nothing without paper.resume)."""
        c = self.ctl
        if not c.paper_resume:
            return {}
        ri = dict(c.run_info) if c.resumed else {}
        # 12 Dec audit 3, super-4: `is not None`: an explicit --hours 0 (a restart in the run's last instant) ends
        # the run now; it used to read as no --hours at all, a run with no end time
        if not ri.get("started"):
            ri = {"started": now, "deadline": now + self.hours * 3600.0 if self.hours is not None else None,
                  "hours": self.hours}
        elif ri.get("deadline") is None and self.hours is not None:   # it had no end time: this start gives it one
            ri.update(deadline=now + self.hours * 3600.0, hours=self.hours)
        c.run_info = ri
        c.save_state()
        return {"resumed": bool(c.resumed), "fresh_why": self.fresh_why, "run_started": ri["started"],
                "run_deadline": ri["deadline"],
                "down_s": round(now - float(c.resumed["saved_at"])) if c.resumed and c.resumed.get("saved_at") else None}

    def _volguard(self):
        """The shared volatility guard (lbot/volguard.py, the market maker's build): only its pre-event pair advice
        is used here. Optional: if it cannot be built, the pair runs on its own deleverage rule and says so."""
        try:
            from .volguard import VolGuard
            vg = VolGuard.from_cfg(self.cfg, self.root)
            if hasattr(vg, "on_trip"):                   # shadow trips (live filter off) go to the journal
                vg.on_trip = lambda sym, kind, range_bps, move_bps: self.journal.write(
                    "volguard_trip", sym=sym, why=kind, range_bps=range_bps, move_bps=move_bps)
            return vg
        except Exception as e:  # noqa: BLE001
            log.warning("volatility guard unavailable (%r): no pre-event pair advice", e)
            return None

    # hedge venue: Lighter-RH (default) or Hyperliquid ------------------------------------------------------------
    def _hedge_creds(self):
        if self.venue == "lighter":
            creds = core.load_creds(self.root)
            if creds.env != self.cfg["dn"]["hedge_env"]:
                raise EnvError(f".env LIGHTER_ENV={creds.env!r} but config dn.hedge_env is "
                               f"{self.cfg['dn']['hedge_env']!r}")
            if creds.env in ("rh", "rh_testnet") and creds.api_key_index == 157:
                raise EnvError("LIGHTER_API_KEY_INDEX 157 is reserved on Lighter-RH: use another index (4..254)")
            if not str(self.cfg["dn"].get("hedge_l1_address") or "").strip():
                raise EnvError("dn.hedge_l1_address is empty: set the wallet that owns the Lighter account (secure "
                               "withdrawals, which an API key can sign, only ever pay out to it)")
            return creds
        from .hyperliquid_exchange import load_hl_creds
        creds = load_hl_creds(self.root)
        if creds.env != self.cfg["dn"]["hedge_env"]:
            raise EnvError(f".env HL_ENV={creds.env!r} but config dn.hedge_env is {self.cfg['dn']['hedge_env']!r}")
        return creds

    async def _lighter_specs(self, env_name: str, default_mmr: float):
        """(specs, max leverage by market, maintenance margin by market) of ONE Lighter exchange, from its own
        market data: Robinhood Chain and Core list their markets, limits and margin separately."""
        markets = self.cfg["markets"]
        env = get_env(env_name)
        async with Rest(env.rest) as rest:
            specs = await load_specs(rest, env, markets)
            det = (await rest.get("/api/v1/orderBookDetails")).get("order_book_details", [])
        by = {x.get("symbol"): x for x in det if x.get("market_type", "perp") == "perp"}
        mx = {s: 10_000.0 / float(by[s]["min_initial_margin_fraction"]) for s in markets
              if float(by.get(s, {}).get("min_initial_margin_fraction") or 0) > 0}
        mmr = {s: float(by[s].get("maintenance_margin_fraction") or 0) / 10_000.0 or default_mmr
               for s in markets if s in by}
        return specs, mx, mmr

    async def _hedge_specs(self):
        """(specs, max leverage by market, maintenance margin by market) from the venue's own market data."""
        markets, d = self.cfg["markets"], self.cfg["dn"]
        if self.venue == "lighter":
            return await self._lighter_specs(d["hedge_env"], float(d["mmr"]["hedge"]))
        env = get_hl_env(d["hedge_env"])
        async with HlRest(env.rest) as rest:
            specs = await load_specs_hl(rest, markets)
            meta = await rest.info({"type": "meta"})
        mx = {a["name"]: float(a.get("maxLeverage") or 0) for a in meta.get("universe", []) if a.get("name") in markets}
        return specs, mx, {s: float(d["mmr"]["hedge"]) for s in markets}

    def _hedge_feed(self, specs):
        if self.venue == "lighter":
            return LighterFeed(get_env(self.cfg["dn"]["hedge_env"]), specs, readonly=(self.mode == "paper"))
        return HlFeed(get_hl_env(self.cfg["dn"]["hedge_env"]), specs)

    def _lighter_paper(self, env_name: str, feed, specs, cap, mmr, fees):
        """A paper account on one Lighter exchange: that exchange's Standard-tier maker/cancel/taker delays."""
        env = get_env(env_name)
        mk, tk = fees
        return DnPaperExchange(feed, specs, cap, (env.maker_delay_ms + 100) / 1000,
                               (env.cancel_delay_ms + 100) / 1000, mk,
                               latency_taker_s=(env.taker_delay_ms + 100) / 1000, taker_fee_bps=tk,
                               mmr_by_sym=mmr, eat_s=self._eat_s())

    def _eat_s(self) -> float:
        """12 Dec audit, paper-4: every paper venue of the pair keeps a quote our IOC took out of its mirror for this
        long (DnPaperExchange), so back-to-back IOCs cannot take the same displayed size twice. It was on only for
        dYdX (30 s, audit N7), and Lighter books may refill sooner, so paper.eat_s can set it; 0 turns it off."""
        return float(self.cfg["paper"].get("eat_s", PAPER_EAT_S))

    def _hedge_paper(self, specs, cap, mmr):
        if self.venue == "lighter":                      # Standard tier: 0/0 fees unless costs_bps overrides them
            return self._lighter_paper(self.cfg["dn"]["hedge_env"], self.hl_feed, specs, cap, mmr,
                                       dncfg.hedge_fees(self.cfg))
        mk, tk = dncfg.hedge_fees(self.cfg)
        lat = self.cfg["paper"].get("latency_hedge_ms", 300) / 1000
        return DnPaperExchange(self.hl_feed, specs, cap, lat, lat, mk, latency_taker_s=lat, taker_fee_bps=tk,
                               mmr_by_sym=mmr, eat_s=self._eat_s())

    async def _hedge_exchange(self, creds, specs, mx):
        venue_max = min(mx.get(s, 1.0) for s in self.cfg["markets"])
        lcfg = dncfg.leg_cfg(self.cfg, HEDGE, venue_max)
        if self.venue == "lighter":
            from .lighter_exchange import LighterExchange
            env = get_env(self.cfg["dn"]["hedge_env"])
            rest = Rest(env.rest, limiter=self.hl_limiter)        # every read counts against the 60/min budget
            await rest.__aenter__()
            self.extra_stoppers.append(rest.close)
            return LighterExchange(env=env, creds=creds, specs=specs, feed=self.hl_feed, rest=rest,
                                   limiter=self.hl_limiter, cfg=lcfg, mode=self.mode, live_ok=(self.mode == "live"))
        from .hyperliquid_exchange import HlExchange
        return HlExchange(env=get_hl_env(self.cfg["dn"]["hedge_env"]), creds=creds, specs=specs, feed=self.hl_feed,
                          cfg=lcfg, mode=self.mode, live_ok=(self.mode == "live"))

    async def _check_keys(self, tx_ex, tx_creds, hl_ex, h_creds) -> None:
        """After both adapters started: the TxFlow agent is not the account key (the adapter already checked that
        it trades for the account), and the Lighter account's L1 wallet is the configured one."""
        agent = str(getattr(tx_ex, "agent_address", "") or "").lower()
        if not agent or agent == tx_creds.account:
            raise EnvError("TXFLOW_AGENT_PRIVATE_KEY must be an approved AGENT key, never the account's own key "
                           "(an account key can withdraw)")
        if self.venue == "lighter":
            d = await hl_ex.rest.get("/api/v1/account", {"by": "index", "value": str(h_creds.account_index)})
            l1 = str(((d.get("accounts") or [{}])[0]).get("l1_address") or "").lower()
            want = str(self.cfg["dn"]["hedge_l1_address"]).strip().lower()
            if not l1 or l1 != want:
                raise EnvError(f"the Lighter account's L1 wallet ({l1[:6]}...{l1[-4:]}) is not dn.hedge_l1_address "
                               f"({want[:6]}...{want[-4:]}): an API key's secure withdrawals pay out to that wallet, "
                               "so it must be yours. Check LIGHTER_ACCOUNT_INDEX")

    async def _txflow_exchange(self, env, creds, specs, mx):
        """The TxFlow order adapter belongs to the market-maker build (lbot/txflow_exchange.py)."""
        try:
            from .txflow_exchange import TxFlowExchange  # type: ignore[import-not-found]
        except ImportError:
            raise EnvError("the TxFlow order adapter (lbot/txflow_exchange.py) is not in this checkout yet: "
                           "testnet/live pair runs need it") from None
        venue_max = min(mx.get(s, 1.0) for s in self.cfg["markets"])
        return TxFlowExchange(env=env, creds=creds, specs=specs, feed=self.tx_feed,
                              cfg=dncfg.leg_cfg(self.cfg, TX, venue_max), mode=self.mode,
                              live_ok=(self.mode == "live"))

    # ------------------------------------------------------------------ funding
    def _stats_fresh(self, leg: str, sym: str, st: dict, now: float, n: int | None = None) -> bool:
        """A Lighter feed replaces its stats dict on every market_stats message: one that stays the same object is
        stale, and past stale_s is not re-stamped as fresh (funding-stale trips; audit 5, L7). Keyed by (leg, sym)
        so a Lighter primary and a Lighter hedge never share an entry (12 Dec audit, funding-2).

        `n` is the feed's message count for sym (LighterFeed.stats_n). When given it decides, not id(st): CPython
        reuses a freed dict's address, so a live stream could keep one id() and trip a false funding-stale (12 Dec
        audit, funding-2 review). id(st) stays only for a feed without the count."""
        token = ("n", n) if n is not None else ("id", id(st))
        seen = self._stats_seen.get((leg, sym))
        if seen is None or seen[0] != token:
            self._stats_seen[(leg, sym)] = (token, now)
            return True
        return now - seen[1] <= float(self.cfg["dn"]["funding"]["stale_s"])

    async def _poll_funding(self) -> None:
        """Both venues fund hourly. TxFlow publishes percent per hour (activeAssetCtx nodeCtx.funding); Lighter
        percent per hour (market_stats current_funding_rate, on the feed already); Hyperliquid a fraction."""
        from .txflow_marketdata import TxRest
        tx_env = get_env(self.cfg["env"])
        ids = {s: str(sp.market_id) for s, sp in self.ctl.tx.specs.items()}
        poll = float(self.cfg["dn"]["funding"]["poll_s"])
        hl_rest = HlRest(get_hl_env(self.cfg["dn"]["hedge_env"]).rest) if self.venue == "hyperliquid" else None
        async with TxRest(tx_env.rest) as txr:
            if hl_rest is not None:
                await hl_rest.__aenter__()
            try:
                while True:
                    try:
                        if self.primary == "dydx":
                            from .dydx import DydxRest, ticker
                            async with DydxRest(self.denv) as dr:
                                for s in ids:
                                    m = (await dr.markets(s)).get(ticker(s)) or {}
                                    if m.get("oraclePrice") not in (None, ""):
                                        self.tx_feed.oracle[s] = (float(m["oraclePrice"]), time.time())
                                    f = m.get("nextFundingRate")
                                    if f not in (None, ""):
                                        self.fb.update(TX, s, float(f) * 100.0)  # dYdX: a fraction per hour
                        if self.primary == "lighter":       # the same exchange as the hedge: its own stats feed
                            for s in ids:
                                st = self.tx_feed.stats.get(s) or {}
                                # 12 Dec audit, funding-2: the same audit-5 L7 guard as the hedge below. A primary
                                # stats dict that stays the same object is stale and is not re-stamped as fresh,
                                # so a quiet market_stats stream trips funding-stale for the primary too.
                                if not self._stats_fresh(TX, s, st, time.time(),
                                                         getattr(self.tx_feed, "stats_n", {}).get(s)):
                                    continue
                                f = st.get("current_funding_rate")
                                if f not in (None, ""):
                                    self.fb.update(TX, s, float(f))              # Lighter: percent per hour
                        for s, i in ids.items():
                            if self.primary != "txflow":
                                break
                            d = await txr.info({"type": "activeAssetCtx", "coin": i})
                            f = (d.get("nodeCtx") or {}).get("funding")
                            if f not in (None, ""):
                                self.fb.update(TX, s, float(f))                  # percent per hour
                        if hl_rest is None:
                            now = time.time()
                            for s in ids:
                                st = self.hl_feed.stats.get(s) or {}
                                if not self._stats_fresh(HEDGE, s, st, now,
                                                         getattr(self.hl_feed, "stats_n", {}).get(s)):
                                    continue
                                f = st.get("current_funding_rate")
                                if f not in (None, ""):
                                    self.fb.update(HEDGE, s, float(f))           # Lighter: percent per hour
                        else:
                            meta, ctx = await hl_rest.info({"type": "metaAndAssetCtxs"})
                            for j, a in enumerate(meta.get("universe", [])):
                                if a.get("name") in ids and ctx[j].get("funding") not in (None, ""):
                                    self.fb.update(HEDGE, a["name"], float(ctx[j]["funding"]) * 100.0)  # fraction
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:  # noqa: BLE001 - the controller treats stale funding as a blocker
                        log.warning("funding poll failed: %s", e)
                    await asyncio.sleep(poll)
            finally:
                if hl_rest is not None:
                    await hl_rest.__aexit__(None, None, None)

    # ------------------------------------------------------------------ run
    async def run(self, hours: float | None = None, fresh: bool = False) -> None:
        self.hours, self.fresh = hours, fresh
        await self.build()
        awake.hold()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop_event.set)
            except (NotImplementedError, RuntimeError):
                pass
        self.tasks = [asyncio.create_task(self.tx_feed.run(), name="feed-txflow"),
                      asyncio.create_task(self.hl_feed.run(), name="feed-hedge")]
        if not (await self.tx_feed.wait_ready(40.0) and await self.hl_feed.wait_ready(40.0)):
            # 12 Dec audit 3, super-1: this was an EnvError, i.e. exit 2, which every supervisor (the running ones
            # too) reads as a config/key problem and stops for good: a network blip at a restart ended the run.
            # Exit 1 is retried 30 s later by every supervisor version. Shut down cleanly first (feeds, keep-awake,
            # journal); nothing has traded, and the engine never starts without both books
            msg = "order books did not arrive within 40 s on both venues (network?): exit 1, the supervisor will retry"
            log.error("%s", msg)
            print(msg, file=sys.stderr)
            self.exit_code = 1
            await self.shutdown()
            return
        await self._seed_carry()
        if dncfg.settled_feed(self.cfg):
            try:                                         # so the first plan already trades this hour's direction
                b = int(time.time() // 3600) * 3600
                await asyncio.wait_for(self._read_settled(b, self._settled_depth(b)), 90.0)
            except Exception as e:  # noqa: BLE001 - the loop below keeps trying
                log.warning("settled funding history not read at start (%r): the directions stay as saved or as "
                            "configured until it is", e)
            self.tasks.append(asyncio.create_task(self._settled_loop(), name="settled"))
        self.tasks.append(asyncio.create_task(self._poll_funding(), name="funding"))
        for _ in range(100):
            if all(self.fb.carry(s) is not None for s in self.cfg["markets"]):
                break
            await asyncio.sleep(0.2)
        self.ctl.sync_plans_to_positions()
        log.info("pair ready: %s on %s + %s (%s)%s", self.cfg["markets"],
                 self.cfg["dn"].get("primary_env") or self.cfg["env"], self.cfg["dn"]["hedge_env"], self.mode,
                 " [two accounts, one order book: cross-account guard on]" if dncfg.same_book(self.cfg) else "")
        # 12 Dec audit 3, super-4: an explicit --hours 0 (or less) means "end now", not "no end"; absent is no end
        deadline = time.time() + hours * 3600 if hours is not None else None
        if self.ctl.paper_resume:
            deadline = self.ctl.run_info.get("deadline")     # a run that continues keeps its own end time
            self._say_paper_run(deadline)
        self.tasks.append(asyncio.create_task(self.ctl.run(), name="engine-dn"))
        self.tasks.append(asyncio.create_task(DnConsole(read_stdin=True).run(self), name="console"))
        self.tasks.append(asyncio.create_task(self._summary_loop(), name="summary"))
        try:
            while not self.stop_event.is_set():
                await asyncio.sleep(0.5)
                if deadline and time.time() >= deadline:
                    log.info("requested run length reached; stopping")
                    break
                bad = [t for t in self.tasks if t.done() and t.get_name().startswith(("feed", "engine", "funding"))]
                if bad:
                    for t in bad:
                        log.error("task %s ended: %r", t.get_name(), t.exception() if not t.cancelled() else "cancelled")
                    self.exit_code = 1
                    break
        finally:
            await self.shutdown()

    def _say_paper_run(self, deadline: float | None) -> None:
        """paper.resume, once the books are in: say whether this start continues a saved run, and what came back."""
        c, now = self.ctl, time.time()
        end = "no end time" if deadline is None else f"ends {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(deadline))}"
        if not c.resumed:
            log.info("paper run: FRESH (%s), %s", self.fresh_why, end)
            return
        eq = {l.name: l.equity() for l in (c.tx, c.hl)}
        down = now - float(c.resumed.get("saved_at") or now)
        log.warning("paper run: CONTINUES after %.0f s down, %s; equity txflow %s hedge %s; positions %s", down, end,
                    *(None if eq[n] is None else round(eq[n], 2) for n in (TX, HEDGE)), c.resumed["units"])
        self.journal.write("resume", down_s=round(down), equity=eq, units=c.resumed["units"],
                           run_started=c.run_info.get("started"), run_deadline=deadline)

    @staticmethod
    async def _lighter_funding_rows(env_name: str, market_id: int, since: int, now: float, h: int) -> dict:
        """{hour it was paid (epoch s): (settled funding in percent per hour, USD per unit of position)} of one
        market on one Lighter exchange, both + when longs paid (/api/v1/fundings: `rate` and `value` are
        magnitudes, `direction` says who paid; `value` is the exchange's mark x rate)."""
        async with Rest(get_env(env_name).rest) as rest:
            r = await rest.get("/api/v1/fundings", {"market_id": market_id, "resolution": "1h",
                                                    "start_timestamp": since, "end_timestamp": int(now),
                                                    "count_back": min(750, h + 2)})
        out = {}
        for x in r.get("fundings") or []:
            sign = 1.0 if x.get("direction") == "long" else -1.0
            out[int(round(int(x["timestamp"]) / 3600.0)) * 3600] = (sign * float(x["rate"]),   # PERCENT/h
                                                                    sign * float(x.get("value") or 0.0))
        return out

    @staticmethod
    async def _lighter_funding_history(env_name: str, market_id: int, since: int, now: float, h: int) -> dict:
        """{hour (epoch s): settled funding, percent per hour, + = longs paid} of one market on one Lighter
        exchange."""
        rows = await DnApp._lighter_funding_rows(env_name, market_id, since, now, h)
        return {t: rate for t, (rate, _) in rows.items()}

    async def _read_settled(self, boundary: int, hours: int) -> bool:
        """Read the last `hours` of settled funding of every market on both exchanges into the controller. True
        when the hour that ended at `boundary` is there for all of them."""
        d, now, ok = self.cfg["dn"], time.time(), True
        since = boundary - hours * 3600
        for s in self.cfg["markets"]:
            for venue, env, feed in ((TX, d["primary_env"], self.tx_feed), (HEDGE, d["hedge_env"], self.hl_feed)):
                rows = await self._lighter_funding_rows(env, feed.specs[s].market_id, since, now, hours)
                self.ctl.note_settled(venue, s, rows)
                ok &= boundary in rows
                await asyncio.sleep(SETTLED_PAUSE_S)     # public REST, a few calls an hour: never in a burst
        return ok

    def _settled_depth(self, boundary: int) -> int:
        """Hours to read: the rule's window and a week to run it over on the first read, afterwards a few, and
        everything missed when the computer slept or the exchange's history was unreachable for a while."""
        c = self.ctl
        newest = [max(c.settled.get((v, s)) or {0: 0}) for v in (TX, HEDGE) for s in self.cfg["markets"]]
        if not all(newest):
            auto = dncfg.boost_auto(self.cfg)
            w = auto[0] if auto else 0
            owed = 0 if c._funding_hour is None else boundary // 3600 - c._funding_hour   # hours down (a resumed run)
            # 13 Dec audit 5, gap-1: the hours it was down are run through the hourly rule from the oldest restored
            # gap_hour on, each over the window_h hours that end with it, so the read reaches window_h before that
            # hour (it stopped window_h short after about 172 h down, and the rule could come out the other way).
            # Paper without paper.resume restores gap_hour but not the funding hour: gap_hour alone sets it then
            back = max([owed] + [(boundary - h) // 3600 for h in c.gap_hour.values()])
            want = max(w + 168, back + w) + 2
            if want > 750 and not getattr(self, "_depth_cut_said", False):
                self._depth_cut_said = True
                log.warning("settled funding: the first read needs %d h (the saved hour is %d h back, window %d h) "
                            "but Lighter returns at most 750: the hourly rule's first hours after the restart are "
                            "counted on part of their window", want, back, w)
            return min(750, want)
        return min(750, max(6, (boundary - min(newest)) // 3600 + 3))

    async def _settled_loop(self) -> None:
        """Two Lighter exchanges: a little after every change of hour, read what both SETTLED for it. The
        controller books the funding at it, counts the hour against Lighter's hourly Hedge boost and lets the
        directions follow (dn.boost.auto). A failed read is tried again; without one for funding.settle_wait_s
        the hour is booked at the polled rate, as it always was."""
        while True:
            boundary = int(time.time() // 3600) * 3600
            got = False
            try:
                got = await self._read_settled(boundary, self._settled_depth(boundary))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the next try is seconds away
                log.warning("settled funding read failed: %r", e)
            now = time.time()
            if got or now - boundary > SETTLED_GIVE_UP_S:
                if not got:
                    log.warning("no settled funding for the hour that ended %s on every market: next try after the "
                                "next hour", time.strftime("%H:%M", time.localtime(boundary)))
                nxt = (int(now // 3600) + 1) * 3600 + SETTLED_DELAY_S
            else:
                nxt = now + SETTLED_RETRY_S
            await asyncio.sleep(max(1.0, nxt - time.time()))

    async def _seed_carry(self) -> None:
        """dn.carry.seed_h (Lighter hedge; dYdX or Lighter primary): start the carry EMAs from that many hours of
        settled hourly funding (dYdX historicalFunding, Lighter /api/v1/fundings), so the trailing mean exists from
        the first minute instead of from one poll (audit 8, M4). A market restored from the state file keeps its
        EMA. Best effort: a failed read leaves the EMAs to start from the first poll, as before, and says so."""
        h = int(float(self.cfg["dn"]["carry"].get("seed_h") or 0))
        if not h or self.primary not in ("dydx", "lighter") or self.venue != "lighter" or dncfg.same_book(self.cfg):
            return                                       # one book: both legs get the same funding, the carry is 0
        now = time.time()
        since = (int(now // 3600) - h) * 3600
        d = self.cfg["dn"]
        for s in self.cfg["markets"]:
            if self.fb.carry(s) is not None:
                continue
            try:
                if self.primary == "dydx":
                    from .dydx import DydxRest
                    async with DydxRest(self.denv) as dr:
                        dy = await dr.funding_history(s, since)
                else:
                    dy = await self._lighter_funding_history(d["primary_env"], self.tx_feed.specs[s].market_id,
                                                             since, now, h)
                li = await self._lighter_funding_history(d["hedge_env"], self.hl_feed.specs[s].market_id,
                                                         since, now, h)
                rows = [(t, li[t] - dy[t]) for t in sorted(set(dy) & set(li))]     # carry = hedge - primary
                self.fb.seed(s, rows)
                self.journal.write("carry-seed", sym=s, hours=len(rows), dydx_hours=len(dy), hedge_hours=len(li),
                                   carry_ema=self.fb.carry(s), carry_exit=self.fb.carry_exit(s),
                                   mean=sum(c for _, c in rows) / len(rows) if rows else None)
                log.info("carry seeded for %s from %d h of settled funding: EMA %.5f %%/h", s, len(rows),
                         self.fb.carry(s) or 0.0)
            except Exception as e:  # noqa: BLE001 - the poll starts the EMA instead
                self.journal.write("carry-seed-failed", sym=s, error=repr(e))
                log.warning("carry history for %s unavailable (%r): the EMA starts from the first poll", s, e)

    async def _summary_loop(self) -> None:
        from .strategies.dn_report import write_summary
        while True:
            await asyncio.sleep(60)
            try:
                write_summary(self)
            except Exception:  # noqa: BLE001
                log.exception("summary failed")

    async def shutdown(self) -> None:
        """Cancel every resting order on both venues; positions stay (they are hedged) and say so."""
        log.info("shutting down")
        awake.release()
        if self.ctl is not None:
            self.ctl.request_stop()
            try:
                await self.ctl.cancel_all("shutdown")
                await self.ctl.drain(5.0)                  # fills that land while the cancels travel get hedged
                if any(o.status != "cancelling" for l in (self.ctl.tx, self.ctl.hl) for o in l.exchange.live_orders()):
                    await self.ctl.cancel_all("shutdown, after the drain")    # nothing rests behind us (audit-4 M2)
                for s in self.cfg["markets"]:
                    t, h = self.ctl.tx.exchange.pos_units(s), self.ctl.hl.exchange.pos_units(s)
                    if t or h:
                        log.warning("shutdown: %s stays open: txflow %+.6f, hedge %+.6f (net %+.6f)", s, t, h, t + h)
                # 13 Dec audit 5, end-2: the final ledger in the journal too, its P&L refreshed as the tick does. Only
                # the tick wrote one, every 300 s, and every report reads the journal: a finished run's journal
                # trailed its own ledger by up to 5 minutes. Its own try: a journal problem never skips save_state
                try:
                    c = self.ctl
                    eq = c.trusted_equity()
                    if eq is not None:
                        if c.ledger.start_equity is None:
                            c.ledger.start_equity = eq
                        c.ledger.pnl_usd = eq - c.ledger.start_equity
                    c.journal.write("ledger", **c.ledger.as_dict())
                except Exception:  # noqa: BLE001
                    log.exception("shutdown: the final ledger record")
                from .strategies.dn_report import write_summary
                write_summary(self)
            except Exception:  # noqa: BLE001
                log.exception("shutdown cancel")
            self.ctl.save_state()
        for f in (getattr(self, "tx_feed", None), getattr(self, "hl_feed", None)):
            if f is not None:
                f.stop()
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
        self.journal.close()


# ---------------------------------------------------------------------------------------------- console

HELP = """pair bot commands (python -m lbot.ctl --to dn-<mode> <command>):
  status        one status line
  pos           both legs, net delta, naked USD, liquidation distance
  orders        resting / in-flight orders on both venues
  plan          targets, carry, basis
  ledger        this epoch's points inputs and costs
  risk          halts, pair day P&L, vetoes per leg
  kill | pause  cancel resting orders, keep the hedged positions, keep hedging
  exit          orderly exit: maker orders down to flat, hedges follow (until `resume`)
  flatten       urgent pairwise exit: reduce-only IOCs on TxFlow, hedges follow
  resume        clear pause / exit / flatten (not the daily-loss halt, not STOP)
  market off|on <SYM>   stop / restart one market (off = exit it)
  boost <SYM> long|short|off|auto   fixed-direction rule (dn.boost): the PRIMARY leg's side (the hedge takes the
                other); the old direction is exited, then the new one entered. Lasts until a restart: change
                dn.boost.directions in the config as well. Under the hourly rule (dn.boost.auto) the rule leaves a
                direction set here alone until `boost <SYM> auto`
  rebase <USD>  after YOU moved collateral in (+) or out (-): today's pair start equity moves by that amount
                (moving money BETWEEN the venues: `rebase -X` before sending, `rebase +X` once it arrived)
  paper-transfer <USD> to primary|hedge [<minutes>]   PAPER ONLY: simulated collateral goes from the other paper
                account to the one named, to rehearse the move a COLLATERAL alert asks for. No minutes: at once.
                With minutes it is on its way that long, so do the real steps around it: `kill`, `rebase -X`, this
                command, and once it arrived `rebase +X`, `resume`. Refused on testnet and live: the bot never
                moves funds
  tuning        loop 1 (cost self-tuning): knobs, bounds, samples, last changes
  revert-tuning put every tuned knob back to its config value
The STOP file in the bot folder cancels every resting order on both venues and sends nothing else."""


def _day_flat(c) -> bool:
    """12 Dec audit 3, review F: a same-day daily-loss halt with risk.flatten_on_loss_halt flattens whatever the
    console says (`flattening` in _trade reads it), and `resume` does not stop it: the halt stays until 00:00 UTC."""
    return bool(c.pair_risk.loss_halt) and bool(c.cfg["risk"].get("flatten_on_loss_halt", True))


async def handle(app: DnApp, line: str) -> str:
    c = app.ctl
    parts = line.split()
    if not parts or c is None:
        return "" if not parts else "not ready"
    cmd, args = parts[0].lower(), parts[1:]
    pr = c.pair_risk
    if cmd in ("help", "?"):
        return HELP
    if cmd == "status":
        return c.status_line()
    if cmd == "pos":
        return c.pos_text()
    if cmd == "orders":
        return c.orders_text()
    if cmd == "plan":
        return c.plan_text()
    if cmd == "ledger":
        return "\n".join(f"  {k}: {v}" for k, v in c.ledger.as_dict().items())
    if cmd == "risk":
        eq = c.pair_equity()
        h = pr.halted()
        return (f"halted: {h[0] if h else 'no'}\npair day pnl: {pr.day_pnl(eq)} (limit -{pr.p['daily_loss_usd']})\n"
                f"start equity: {pr.start_equity}  pair equity: {eq}\nloss_halt={pr.loss_halt} paused={pr.paused} "
                f"stop_file={pr.stop_file()} cooldown_until={c.cooldown_until:.0f} delever={c.delever} collateral={c.collateral}\n"
                # 13 Dec audit 5, cstate-2: a leg's rate halt is not the pair's (above), and it outlives a restart
                f"rate halt txflow: {c.tx.risk.rate_halt or 'no'}  hedge: {c.hl.risk.rate_halt or 'no'} "
                f"(`resume` clears it)\n"
                f"vetoes txflow: {c.tx.risk.vetoes}\nvetoes hedge: {c.hl.risk.vetoes}")
    if cmd in ("kill", "pause"):
        pr.paused, pr.flatten = "killed from console", False
        # 13 Dec audit, race-4: the legs' gates learn of it NOW (no await in between), not at the next tick's _day:
        # a tick inside an order call went on to place the next market's entry after `kill` was acknowledged
        c._sync_halts()
        c.save_state()
        day_flat = _day_flat(c)
        # review F: `kill` stops a console `flatten` only; a loss-halt or outage flatten keeps going, so the reply
        # must not say the positions stay
        if day_flat:
            # 13 Dec audit 6, review E (noted-5): the flatten no longer ends at 00:00 UTC; from then on `resume` ends it
            return ("paused: resting TxFlow orders are cancelled on the next tick; the daily-loss flatten keeps "
                    "running (reduce-only IOCs): until 00:00 UTC `resume` does not stop it, after that it runs until "
                    "`resume`")
        if c.loss_flatten or c.urgent_flatten:
            return ("paused: resting TxFlow orders are cancelled on the next tick; the "
                    f"{'loss-halt' if c.loss_flatten else 'outage'} flatten keeps running (reduce-only IOCs) "
                    "until `resume`")
        return "paused: resting TxFlow orders are cancelled on the next tick; positions and hedging stay"
    if cmd == "exit":
        c.exit_all = True
        c.save_state()
        # 12 Dec audit 3, console-5: under a pause or halt no maker order goes out, and `resume` (the way out of a
        # pause) clears exit_all too, so "maker orders take every market to flat" was not true. The reply says what
        # happens; the pause is left as it is (a paused bot must not start trading on its own)
        if _day_flat(c):                           # review F: before the halted() branch, which it is one of
            return ("exit noted; the daily-loss halt is already flattening: reduce-only IOCs take every market to "
                    "flat (until 00:00 UTC `resume` does not stop it, after that it runs until `resume`)")
        if c.urgent_flatten or c.loss_flatten or (pr.paused and pr.flatten):
            return ("exit noted; a flatten is already under way: reduce-only IOCs take every market to flat "
                    "(`resume` clears both)")
        h = pr.halted()
        if h is not None:
            return (f"exit noted, but NOTHING exits yet: the bot is paused/halted ({h[0]}) and sends no maker order "
                    f"while it is, and `resume` clears this exit too. To exit with maker orders: `resume` first, "
                    f"then `exit`; `flatten` exits now with reduce-only IOCs (not while the STOP file is there)")
        return "exit: maker orders take every market to flat; hedges follow (`resume` to trade again)"
    if cmd == "flatten":
        pr.paused, pr.flatten = "flatten from console", True
        c._sync_halts()                                  # race-4: as for `kill`
        c.save_state()
        return "flatten: reduce-only IOCs on TxFlow from the next tick, hedges follow (watch `pos`)"
    if cmd == "resume":
        return c.resume()
    if cmd == "tuning":
        return c.tuner.text()
    if cmd == "revert-tuning":
        return c.tuner.revert()
    if cmd == "market" and len(args) == 2 and args[0].lower() in ("on", "off"):
        sym = args[1].upper()
        if sym not in c.plans:
            return f"unknown market {sym}; have {sorted(c.plans)}"
        if args[0].lower() == "off":
            c.disabled.add(sym)
            c.save_state()
            return f"{sym} OFF: exits to flat with maker orders"
        c.disabled.discard(sym)
        c.save_state()
        return f"{sym} ON"
    if cmd == "boost":
        sides = {"long": 1, "+1": 1, "1": 1, "short": -1, "-1": -1, "off": 0, "0": 0, "auto": None}
        if len(args) != 2 or args[1].lower() not in sides:
            return ("usage: boost <SYM> long|short|off|auto  (the PRIMARY leg's side; the hedge leg takes the other; "
                    "auto: back to the hourly rule)")
        return c.set_boost(args[0].upper(), sides[args[1].lower()])
    if cmd == "rebase":
        try:
            amount = float(args[0]) if args else None
        except ValueError:
            amount = None
        msg = pr.rebase(amount)
        if msg.startswith("day start equity") and amount is not None and c.ledger.start_equity is not None:
            c.ledger.start_equity += amount             # the weekly scorecard's P&L ignores transfers too
        return msg
    if cmd == "paper-transfer":                         # <USD> to primary|hedge [<minutes>]; paper only
        try:
            usd, minutes = float(args[0]), float(args[3]) if len(args) > 3 else 0.0
        except (ValueError, IndexError):
            usd, minutes = None, 0.0
        to = args[2].lower() if len(args) in (3, 4) and args[1].lower() == "to" else ""
        return c.paper_move(usd, to, minutes)
    return "unknown command; type help"


class DnConsole(Console):
    """The core console's stdin + file channel, with the pair's command set."""

    @staticmethod
    async def _file_one(app, line: str, rep: Path) -> None:
        from .console import TAG
        tag = "-"
        if line.startswith("@") and " " in line:
            head, rest = line[1:].split(" ", 1)
            if TAG.fullmatch(head):
                tag, line = head, rest.strip()
        if not line:
            return
        log.warning("console (file) command: %s", line)
        app.journal.write("console", source="file", line=line)
        try:
            out = await handle(app, line)
        except Exception as e:  # noqa: BLE001
            out = f"error: {e}"
        try:
            with open(rep, "a", encoding="utf-8", newline="\n") as f:
                f.write(f"<<{tag}>>\n{core.scrub(out or '(no output)')}\n<<end {tag}>>\n")
        except OSError:
            log.exception("console reply not written")

    @staticmethod
    async def _one(app, line: str) -> None:
        try:
            out = await handle(app, line)
        except Exception as e:  # noqa: BLE001
            out = f"error: {e}"
        if out:
            print(core.scrub(out), flush=True)
