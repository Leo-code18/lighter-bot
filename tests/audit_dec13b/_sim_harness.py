"""Audit dec13b, angle sim: the REAL pair (PairController on two real DnPaperExchange legs fed by two real LighterFeed
objects, built as lbot/dn_app.py builds a paper Lighter + Lighter pair) replayed through 10 minutes of recorded public
Lighter websocket messages (BTC on Robinhood Chain = primary, BTC on Core = hedge) under a fake clock that runs on the
recorded receive times. The two loops run at their configured periods (safety at once after a fill, as the wake event
does). Scripted events: console commands, a kill -9 and restart from the saved state, a feed gap with the resubscribe
LighterFeed asks for and a fresh snapshot.

Not a test module (leading underscore). Read-only on the recordings; everything written goes to the tmp root."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

WT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WT))

from lbot.dn_app import PAPER_EAT_S, DnApp, DnPaperExchange, handle, paper_resume_check   # noqa: E402
from lbot.envs import get_env                                                          # noqa: E402
from lbot.journal import Journal                                                       # noqa: E402
from lbot.marketdata import LighterFeed                                                # noqa: E402
from lbot.markets import Book, MarketSpec                                              # noqa: E402
from lbot.orders import Cancel, CancelAll, Modify, Place                               # noqa: E402
from lbot.ratelimit import SlidingWindow                                               # noqa: E402
from lbot.risk import DayStore, RiskManager                                            # noqa: E402
from lbot.strategies import dn_config as dncfg                                         # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, FundingBook, Leg, PairController  # noqa: E402
from lbot.strategies.dn_risk import LegRisk                                            # noqa: E402

# the recording (rec-*.jsonl, specs-*.json): LBOT_REC_DIR, else research/recordings/lighter-20261212 (not in
# git: .gitignore). Missing files skip the replay tests, never fail them
REC = Path(os.environ.get("LBOT_REC_DIR") or WT / "research" / "recordings" / "lighter-20261212")
CFG_FILE = WT / "config.dn-lighter-hedge.example.yaml"      # byte-identical to the running config.dn-lighter-hedge.yaml
H = 3600.0


def have_rec() -> bool:
    return all((REC / f).exists() for f in ("rec-rh.jsonl", "rec-mainnet.jsonl", "specs-rh.json", "specs-mainnet.json"))


_CACHE: dict = {}


def load_events(sym: str = "BTC"):
    """(specs {"tx": (host, spec, mmr), "hl": ...}, [(t, side, msg)] in receive order, both files merged)."""
    if sym in _CACHE:
        return _CACHE[sym]
    specs, ev = {}, []
    for side, host in (("tx", "rh"), ("hl", "mainnet")):
        det = json.load(open(REC / f"specs-{host}.json"))["details"][sym]
        sp = MarketSpec.from_details(det)
        specs[side] = (host, sp, float(det["maintenance_margin_fraction"]) / 10000.0)
        mid = sp.market_id
        chans = (f"order_book:{mid}", f"trade:{mid}")
        with open(REC / f"rec-{host}.jsonl") as f:
            for line in f:
                r = json.loads(line)
                if "raw" not in r or f':{mid}"' not in r["raw"]:
                    continue
                msg = json.loads(r["raw"])
                if msg.get("channel") in chans:
                    ev.append((r["t"], side, msg))
    ev.sort(key=lambda x: x[0])
    _CACHE[sym] = (specs, ev)
    return specs, ev


class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


class SimWindow(SlidingWindow):
    """The account's 60/min window on the replay clock. acquire() cannot sleep on a fake clock: it answers at once
    (what it would get after waiting is counted in `waits`)."""
    waits = 0

    async def acquire(self, n=1, reserve=0, max_wait=None):
        if self.try_acquire(n, reserve):
            return True
        self.waits += 1
        return False


def snap_msg(book: Book, mid: int, spec: MarketSpec) -> dict:
    """The 'subscribed/order_book' a (re)subscribe gets: the venue's book now (here: the shadow mirror)."""
    pd, sd = spec.price_dec, spec.size_dec
    lv = lambda d: [{"price": f"{p / 10 ** pd:.{pd}f}", "size": f"{s / 10 ** sd:.{sd}f}"} for p, s in sorted(d.items())]
    return {"type": "subscribed/order_book", "channel": f"order_book:{mid}",
            "order_book": {"bids": lv(book.bids)[::-1], "asks": lv(book.asks), "nonce": book.nonce,
                           "begin_nonce": book.nonce}}


class Sim:
    def __init__(self, tmp: Path, sym: str = "BTC", cfg_over=None, carry_rates=(0.0012, 0.0010)):
        self.tmp = Path(tmp)
        self.sym = sym
        self.specs, self.events = load_events(sym)
        cfg = dncfg.load_dn_config(CFG_FILE, root=self.tmp)
        cfg["_path"] = str(self.tmp / "config.dn-lighter-hedge.yaml")
        if cfg_over:
            cfg_over(cfg)
            dncfg.validate_dn(cfg)
        self.cfg = cfg
        self.channel = dncfg.channel("paper", cfg)
        self.clock = Clock(self.events[0][0])
        self.rates = carry_rates                   # (primary, hedge) funding, percent per hour (polled and settled)
        self.shadow = {s: Book(self.specs[s][1]) for s in ("tx", "hl")}
        self.down: dict[str, float] = {}           # side -> messages dropped until (gap)
        self.resnap: dict[str, float] = {}         # side -> fresh snapshot due at (after a resubscribe)
        self.proc_down_until: float | None = None  # crash: no process at all until then
        self.log: list = []                        # (t, kind, data)
        self.sends: list = []                      # (t, leg, [op repr], paused, flatten, exit, results ok)
        self.naked: list = []                      # closed episodes (start, end, max units)
        self._nk = None
        self.fails: list = []
        self.untracked: list = []
        self.crashes = 0
        self.restarts: list = []
        self.max_abs = {"tx": 0.0, "hl": 0.0}
        self.windows = []
        self.ctl = None
        self._build()

    # ---------------------------------------------------------------- build (dn_app.build, paper, Lighter + Lighter)
    def _build(self) -> None:
        cfg, clock, sym = self.cfg, self.clock, self.sym
        root = self.tmp
        d = cfg["dn"]
        _, sp_tx, mmr_tx = self.specs["tx"]
        _, sp_hl, mmr_hl = self.specs["hl"]
        stx, shl = {sym: sp_tx}, {sym: sp_hl}
        self.txf = LighterFeed(get_env(d["primary_env"]), stx, readonly=True, clock=clock)
        self.hlf = LighterFeed(get_env(d["hedge_env"]), shl, readonly=True, clock=clock)
        eat = float(cfg["paper"].get("eat_s", PAPER_EAT_S))

        def paper(env_name, feed, specs, cap, mmr, fees):
            env = get_env(env_name)
            mk, tk = fees
            return DnPaperExchange(feed, specs, cap, (env.maker_delay_ms + 100) / 1000,
                                   (env.cancel_delay_ms + 100) / 1000, mk,
                                   latency_taker_s=(env.taker_delay_ms + 100) / 1000, taker_fee_bps=tk,
                                   mmr_by_sym=mmr, eat_s=eat, clock=clock)
        cap, hl_cap = cfg["capital_usd"], d["hedge_capital_usd"]
        self.tx = paper(d["primary_env"], self.txf, stx, cap, {sym: mmr_tx}, dncfg.HEDGE_FEES["lighter"])
        self.hl = paper(d["hedge_env"], self.hlf, shl, hl_cap, {sym: mmr_hl}, dncfg.hedge_fees(cfg))
        for f, ex in ((self.txf, self.tx), (self.hlf, self.hl)):
            f.on_trades.append(ex.on_trades)
            f.on_book.append(ex.on_book)
        rpm = int(d["hedge_limits"]["requests_per_min"])
        self.tx_lim, self.hl_lim = SimWindow(rpm, clock=clock), SimWindow(rpm, clock=clock)
        tx_risk = LegRisk(dncfg.leg_risk_params(cfg, TX), cap, stx, root, leg=TX, dn=d, clock=clock)
        hl_risk = LegRisk(dncfg.leg_risk_params(cfg, HEDGE), hl_cap, shl, root, leg=HEDGE, dn=d, clock=clock)
        sdir = root / "state"
        self.state_path = sdir / f"{self.channel}-{cfg['env']}-paper.json"
        pair = RiskManager(dncfg.leg_risk_params(cfg), cap + hl_cap, stx, root,
                           day_store=DayStore(sdir / f"{self.channel}-day-{cfg['env']}-paper.json"), clock=clock)
        for ex, r in ((self.tx, tx_risk), (self.hl, hl_risk)):
            if hasattr(ex, "approver"):
                ex.approver = r.approve
                ex.halt_check = r.stop_halt if r is hl_risk else r.halted
        self.fb = FundingBook(d["carry"]["tau_h"], clock, d["carry"].get("exit_tau_h"))
        tx_leg = Leg(TX, self.tx, self.txf, stx, tx_risk, paper=True, mmr={sym: mmr_tx}, venue="lighter",
                     limiter=self.tx_lim)
        hl_leg = Leg(HEDGE, self.hl, self.hlf, shl, hl_risk, paper=True, mmr={sym: mmr_hl}, venue="lighter",
                     limiter=self.hl_lim)
        self.journal = Journal(root / "logs" / self.channel, prefix="dn")
        self.ctl = PairController(cfg, "paper", tx_leg, hl_leg, self.journal, pair, self.fb, clock=clock,
                                  state_path=self.state_path, tuning_path=sdir / f"{self.channel}-tuning-paper.json",
                                  account=None, hedge_account=None, volguard=None)
        self.ctl.mono = clock
        assert not self.ctl.load_error
        app = DnApp.__new__(DnApp)
        app.cfg, app.ctl, app.hours, app.fresh_why = cfg, self.ctl, None, None
        app.journal = self.journal
        self.app = app
        app._paper_run(clock())
        for ex, leg in ((self.tx, "tx"), (self.hl, "hl")):
            orig = ex.submit

            async def sub(ops, _orig=orig, _leg=leg):
                c = self.ctl
                pr = c.pair_risk
                rep = await _orig(ops)
                self.sends.append((self.clock(), _leg, [self._op(o) for o in ops], pr.paused, pr.flatten,
                                   c.exit_all, [getattr(r, "ok", None) for r in rep.results]))
                return rep
            ex.submit = sub
        self.started = False

    @staticmethod
    def _op(a):
        o = getattr(a, "op", a)
        return (type(o).__name__, getattr(o, "cid", None), getattr(o, "is_ask", None), getattr(o, "price", None),
                getattr(o, "size", None), getattr(o, "tag", None), getattr(o, "tif", None),
                getattr(o, "reduce_only", None))

    # ---------------------------------------------------------------- the start (dn_app.run, after both books)
    def _settled_rows(self, rate):
        b = int(self.clock() // H) * 3600
        mid = self.ctl.hl.mid(self.sym) or 90000.0
        return {b - k * 3600: (rate, mid * rate / 100.0) for k in range(0, 220)}

    def _poll(self):
        self.fb.update(TX, self.sym, self.rates[0])
        self.fb.update(HEDGE, self.sym, self.rates[1])

    def _start(self) -> None:
        c = self.ctl
        if self.fb.carry(self.sym) is None:                  # _seed_carry: carry = hedge - primary, hourly rows
            b = int(self.clock() // H) * 3600
            self.fb.seed(self.sym, [(b - k * 3600, self.rates[1] - self.rates[0]) for k in range(168, 0, -1)])
        c.note_settled(TX, self.sym, self._settled_rows(self.rates[0]))
        c.note_settled(HEDGE, self.sym, self._settled_rows(self.rates[1]))
        self._poll()
        c.sync_plans_to_positions()
        self.started = True
        self.next_safety = self.clock() + float(c.d["safety_tick_s"])
        self.next_main = self.clock() + float(c.d["tick_s"])
        self.next_poll = self.clock() + float(c.d["funding"]["poll_s"])

    # ---------------------------------------------------------------- ticks and checks
    async def _safety(self):
        if await self.ctl.safety_tick():
            self.fails.append((self.clock(), "safety"))
        self.ctl.wake.clear()
        self._check()

    async def _main(self):
        if await self.ctl.tick():
            self.fails.append((self.clock(), "main"))
        self._check()

    def tol_u(self) -> float:
        return max(self.specs["tx"][1].step, self.specs["hl"][1].step) + 1e-12

    def _check(self) -> None:
        c, s, now = self.ctl, self.sym, self.clock()
        tu, hu = self.tx.pos_units(s), self.hl.pos_units(s)
        self.max_abs["tx"] = max(self.max_abs["tx"], abs(tu))
        self.max_abs["hl"] = max(self.max_abs["hl"], abs(hu))
        net = tu + hu
        if abs(net) > self.tol_u():
            if self._nk is None:
                self._nk = [now, now, abs(net)]
            self._nk[1] = now
            self._nk[2] = max(self._nk[2], abs(net))
        elif self._nk is not None:
            self._nk[1] = now
            self.naked.append(tuple(self._nk))
            self._nk = None
        tracked = set()
        for dd in (c.work, c.mhedge, c.hedge_cid, c.unwind_cid):
            tracked |= {v for v in dd.values() if v is not None}
        for ex, name in ((self.tx, TX), (self.hl, HEDGE)):
            for o in ex.orders.values():
                if o.cid not in tracked and o.status != "cancelling":
                    self.untracked.append((now, name, o.cid, o.tag, o.status, o.size))

    # ---------------------------------------------------------------- events
    async def console(self, line: str) -> str:
        self.app.ctl = self.ctl
        r = await handle(self.app, line)
        self.log.append((self.clock(), "console", line, r))
        return r

    def crash(self, down_s: float) -> None:
        c = self.ctl
        self.crashes += 1
        self.dead = {"t": self.clock(), "tx": self.tx.snapshot(), "hl": self.hl.snapshot(),
                     "eq": c.pair_equity(), "ledger": c.ledger.as_dict(), "saved_at": c._paper_saved,
                     "fund": (c.tx.funding_paid, c.hl.funding_paid), "ctl": c, "txex": self.tx, "hlex": self.hl}
        if self._nk is not None:                  # the episode goes on through the restart
            pass
        self.ctl = None
        self.proc_down_until = self.clock() + down_s
        self.log.append((self.clock(), "crash", down_s))

    def _restart(self) -> None:
        why = paper_resume_check(self.state_path, self.cfg, self.clock())
        assert why is None, why
        self._build()
        for side, f in (("tx", self.txf), ("hl", self.hlf)):         # feed.run: connect, subscribe, snapshot
            f.connected = True
            f.handle(snap_msg(self.shadow[side], self.specs[side][1].market_id, self.specs[side][1]))
        self.restarts.append({"t": self.clock(), "dead": self.dead, "tx": self.tx.snapshot(),
                              "hl": self.hl.snapshot(), "eq": self.ctl.pair_equity(),
                              "fund": (self.ctl.tx.funding_paid, self.ctl.hl.funding_paid),
                              "dead_eq_now": self._dead_eq_now()})
        self._start()
        self.log.append((self.clock(), "restart"))

    def _dead_eq_now(self):
        """The dead process's accounts valued on the books of now (same prices as the restarted ones)."""
        d = self.dead
        for ex, f in ((d["txex"], self.txf), (d["hlex"], self.hlf)):
            ex.feed = f
        c = d["ctl"]
        c.tx.feed, c.hl.feed = self.txf, self.hlf
        return c.pair_equity()

    def gap(self, side: str, dur: float) -> None:
        self.down[side] = self.clock() + dur
        self.log.append((self.clock(), "gap", side, dur))

    # ---------------------------------------------------------------- the replay
    async def _due(self, t: float, sched: list) -> None:
        """Run everything scheduled up to t, in time order."""
        while True:
            cand = []
            if self.proc_down_until is not None:
                if self.proc_down_until <= t:
                    cand.append((self.proc_down_until, 0, "restart"))
            elif self.started:
                cand.append((self.next_safety, 2, "safety"))
                cand.append((self.next_main, 3, "main"))
                cand.append((self.next_poll, 4, "poll"))
            for side, at in self.resnap.items():
                cand.append((at, 1, "resnap:" + side))
            if sched:
                cand.append((sched[0][0], 1, "event"))
            cand = [x for x in cand if x[0] <= t]
            if not cand:
                return
            at, _, kind = min(cand)
            self.clock.t = max(self.clock.t, at)
            if kind == "restart":
                self.proc_down_until = None
                self._restart()
            elif kind == "safety":
                self.next_safety = at + float(self.ctl.d["safety_tick_s"])
                await self._safety()
            elif kind == "main":
                self.next_main = at + float(self.ctl.d["tick_s"])
                await self._main()
            elif kind == "poll":
                self.next_poll = at + float(self.ctl.d["funding"]["poll_s"])
                self._poll()
            elif kind.startswith("resnap:"):
                side = kind.split(":")[1]
                del self.resnap[side]
                if self.ctl is not None:
                    f = self.txf if side == "tx" else self.hlf
                    f.handle(snap_msg(self.shadow[side], self.specs[side][1].market_id, self.specs[side][1]))
            else:
                _, fn = sched.pop(0)
                if self.ctl is not None or getattr(fn, "any_time", False):
                    r = fn(self)
                    if hasattr(r, "__await__"):
                        await r

    async def run(self, sched: list | None = None, until: float | None = None, on_tick=None) -> None:
        """sched: [(offset from the first message in s, fn(sim))]."""
        t0 = self.events[0][0]
        sched = sorted([(t0 + off, fn) for off, fn in (sched or [])], key=lambda x: x[0])
        for t, side, msg in self.events:
            if until is not None and t > t0 + until:
                break
            await self._due(t, sched)
            self.clock.t = max(self.clock.t, t)
            # the venue's book (always), then what this process receives
            sh = self.shadow[side]
            typ = msg.get("type")
            if typ == "subscribed/order_book":
                sh.snapshot(msg["order_book"], t)
            elif typ == "update/order_book":
                sh.apply(msg["order_book"], t)
            if self.proc_down_until is not None or self.ctl is None:
                continue
            if side in self.down:
                if t < self.down[side]:
                    continue
                del self.down[side]
            if side in self.resnap and typ == "update/order_book":
                continue                          # unsubscribed: the new subscription's snapshot carries it
            f = self.txf if side == "tx" else self.hlf
            f.connected = True
            resub = f.handle(msg)
            if resub:
                self.resnap[side] = t + 0.15
                self.log.append((t, "resub", side))
            if not self.started and self.txf.ready() and self.hlf.ready():
                self._start()
            if self.started and self.ctl.wake.is_set():
                await self._safety()
            if on_tick is not None:
                on_tick(self)

    # ---------------------------------------------------------------- after the run
    def journal_recs(self, kind=None):
        recs = []
        for f in sorted((self.tmp / "logs" / self.channel).glob("dn-*.jsonl")):
            recs += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
        return [r for r in recs if kind is None or r.get("kind") == kind]

    def req_max_per_min(self):
        out = {}
        for leg in ("tx", "hl"):
            ts = sorted(t for t, l, *_ in self.sends if l == leg)
            best, j = 0, 0
            for i, t in enumerate(ts):
                while ts[j] <= t - 60.0:
                    j += 1
                best = max(best, i - j + 1)
            out[leg] = best
        return out
