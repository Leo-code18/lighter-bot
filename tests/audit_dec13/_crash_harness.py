"""Audit dec13, angle crash: the REAL PairController on two real DnPaperExchange legs (paper.resume on, the hourly
direction rule on settled funding), fed by a synthetic market under a fake clock, with crashes: the controller is
dropped without any shutdown and a new one is built from the saved state file, as a restart of the bot does
(dn_app.build: paper_resume_check first, then the controller loads the file, then _paper_run saves at once; dn_app.run:
the settled history is read back a window and more, then sync_plans_to_positions, then the loops).

Not a test module (leading underscore): test_crash_*.py import it."""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import dn_fixtures                                                  # noqa: E402
from dn_fixtures import Clock, build_pair, make_cfg, tick_all       # noqa: E402
from lbot.dn_app import DnApp, DnPaperExchange, handle, paper_resume_check   # noqa: E402
from lbot.marketdata import Trade                                    # noqa: E402
from lbot.markets import MarketSpec                                  # noqa: E402
from lbot.strategies import dn_config as dncfg                       # noqa: E402
from lbot.strategies.delta_neutral import HEDGE, TX, epoch_start     # noqa: E402

H = 3600.0
# Lighter-like grids on both legs (the "lighter" kind of the 12 Dec combo fuzz)
TX_BTC = MarketSpec("BTC", 1, 1, 5, 0.0002, 10.0)
HL_BTC = MarketSpec("BTC", 0, 1, 4, 0.0001, 10.0)
MONDAY = epoch_start(1_800_000_000) + 7 * 86400                      # a Monday 00:00 UTC


class DPX(DnPaperExchange):
    """As dn_app builds a Lighter paper leg: a maintenance margin per market and eat_s on."""

    def __init__(self, feed, specs, *a, mmr=0.012, **kw):
        super().__init__(feed, specs, *a, mmr_by_sym={s: mmr for s in specs}, eat_s=30.0, **kw)


def crash_cfg(tmp: Path, window_h=6, lead=1, daily_loss=None, **over) -> dict:
    over.setdefault("alloc", {"mode": "equal", "max_weight": 1.0})
    over.setdefault("turnover", "active")
    cfg = make_cfg(tmp, profile="mechanics", primary_env="rh", hedge_env="mainnet",
                   boost={"directions": {"BTC": -1}, "auto": {"window_h": window_h, "lead": lead}},
                   funding={"settled": True}, **over)
    cfg["markets"] = ["BTC"]
    cfg["paper"]["resume"] = True
    if daily_loss is not None:
        cfg["risk"]["daily_loss_usd"] = float(daily_loss)
    dncfg.validate_dn(cfg)
    return cfg


class World:
    """One pair run. `crash()` drops the controller as a kill -9 would and `restart()` builds the next one."""

    def __init__(self, tmp: Path, monkeypatch, seed: int = 0, start: float | None = None, cfg: dict | None = None,
                 gap_flip_p: float = 0.08):
        monkeypatch.setattr(dn_fixtures, "PaperExchange", DPX)
        monkeypatch.setattr(dn_fixtures, "TX_SPECS", {**dn_fixtures.TX_SPECS, "BTC": TX_BTC})
        self.tmp = tmp
        self.rng = random.Random(seed)
        self.clock = Clock(MONDAY - 2.5 * H + 60.0 if start is None else start)
        self.cfg = cfg or crash_cfg(tmp)
        self.hls = {**dn_fixtures.HL_SPECS, "BTC": HL_BTC}
        self.mid = 80000.0
        self.basis_bps = 11.0                     # the hedge's mid over the primary's
        self.gap_sign = -1                        # the sign of the settled gap (primary - hedge funding)
        self.gap_flip_p = gap_flip_p
        self.hist: dict[int, tuple[float, float]] = {}     # hour (epoch s) -> (primary %/h, hedge %/h), settled
        self.down: dict[str, int] = {}            # "tx"/"hl" -> ticks of feed outage left
        self.i = 0
        self.crashes = 0
        self.notes: list = []
        self.tid = 0
        self.ctl = None
        self.venue_truth = False
        self._build()
        self._seed_history()
        self.feed_settled()

    # ---------------------------------------------------------------- build / crash / restart
    def _build(self) -> None:
        self.ctl, self.txf, self.hlf, self.tx, self.hl = build_pair(self.tmp, self.clock, self.cfg, carry=0.0,
                                                                    hedge_specs=self.hls)
        app = DnApp.__new__(DnApp)
        app.cfg, app.ctl, app.hours, app.fresh_why = self.cfg, self.ctl, None, None
        self.app = app
        app._paper_run(self.clock())              # dn_app.build: the run's clock, saved at once
        self.books()

    def crash(self) -> dict:
        """kill -9: nothing is cancelled, nothing saved. Returns what the dead process had, for the checks."""
        c = self.ctl
        before = {"t": self.clock(), "tx": self.tx.pos_units("BTC"), "hl": self.hl.pos_units("BTC"),
                  "boost": c.planner.boost.get("BTC"), "paused": c.pair_risk.paused, "flatten": c.pair_risk.flatten,
                  "loss_halt": c.pair_risk.loss_halt, "exit_all": c.exit_all, "urgent": c.urgent_flatten,
                  "loss_flatten": c.loss_flatten, "eq": c.pair_equity(), "plan": dict(c.plans["BTC"].__dict__),
                  "fills": len(self.tx.fills) + len(self.hl.fills), "ledger": c.ledger.as_dict(),
                  "saved": json.loads(c.state_path.read_text(encoding="utf-8")) if c.state_path.exists() else None}
        # what a real venue would still hold after the crash (testnet/live: the venue is the truth, not the file)
        self._venue = (self.tx.snapshot(), self.hl.snapshot(), c.tx.funding_paid, c.hl.funding_paid)
        self.ctl = None
        self.crashes += 1
        return before

    async def restart(self) -> None:
        why = paper_resume_check(self.tmp / "state" / "dn.json", self.cfg, self.clock())
        assert why is None, why
        self._build()
        if self.venue_truth:                      # live-like: the accounts as the venue holds them, the rest from file
            tx, hl, ftx, fhl = self._venue
            self.tx.restore(tx)
            self.hl.restore(hl)
            self.ctl.tx.funding_paid, self.ctl.hl.funding_paid = ftx, fhl
        self.feed_settled()                       # dn_app.run: the settled history is read before the first plan
        self.ctl.sync_plans_to_positions()

    # ---------------------------------------------------------------- the market
    def _snap(self, feed, spec, mid, n_levels=4, size=0.05):
        tick = 10 ** -spec.price_dec
        bid = round((mid - 0.5) / tick) * tick
        ask = bid + max(tick, 1.0)
        f = lambda p: f"{p:.{spec.price_dec}f}"
        g = lambda s: f"{s:.{spec.size_dec}f}"
        bids = [{"price": f(bid - k * 1.0), "size": g(size * (1 + k))} for k in range(n_levels)]
        asks = [{"price": f(ask + k * 1.0), "size": g(size * (1 + k))} for k in range(n_levels)]
        feed._n += 1
        feed.books["BTC"].snapshot({"bids": bids, "asks": asks, "nonce": feed._n}, self.clock())
        feed.last_msg = self.clock()
        for cb in feed.on_book:
            cb("BTC")

    def books(self) -> None:
        if "tx" not in self.down:
            self._snap(self.txf, self.txf.specs["BTC"], self.mid)
        if "hl" not in self.down:
            self._snap(self.hlf, self.hlf.specs["BTC"], self.mid * (1 + self.basis_bps / 1e4))

    def trade(self, feed, price, size, taker_buy):
        self.tid += 1
        for cb in feed.on_trades:
            cb("BTC", [Trade("BTC", self.tid, price, size, 0, taker_buy, 1, 2)])

    def outage(self, which: str, ticks: int) -> None:
        feed = self.txf if which == "tx" else self.hlf
        feed.books["BTC"].reset()
        feed.connected = False
        self.down[which] = ticks

    # ---------------------------------------------------------------- settled funding (dn_app._settled_loop)
    def _gap_for(self, h: int) -> tuple[float, float]:
        if self.rng.random() < self.gap_flip_p:
            self.gap_sign = -self.gap_sign
        g = self.gap_sign * self.rng.choice([0.0002, 0.0004, 0.0007]) if self.rng.random() < 0.85 else 0.0
        return 0.0010 + g, 0.0010

    def _seed_history(self) -> None:
        h0 = int(self.clock() // H) * 3600
        for k in range(12, 0, -1):
            self.hist[h0 - (k - 1) * 3600] = (0.0010 - 0.0004, 0.0010)   # a gap that says SHORT (as configured)

    def feed_settled(self) -> None:
        c = self.ctl
        c.note_settled(TX, "BTC", {h: (p, self.mid * p / 100.0) for h, (p, _) in self.hist.items()})
        c.note_settled(HEDGE, "BTC", {h: (q, self.mid * q / 100.0) for h, (_, q) in self.hist.items()})

    def rule_dir(self, start: int = -1) -> int:
        """The direction the hourly rule gives on the whole settled history (dn_gap.replay)."""
        from lbot.strategies import dn_gap
        hours = sorted(self.hist)
        gaps = [self.hist[h][0] - self.hist[h][1] for h in hours]
        w, lead = dncfg.boost_auto(self.cfg)
        return dn_gap.replay(gaps, start, w, lead)[-1] if gaps else start

    # ---------------------------------------------------------------- one step
    async def tick(self, dt: float = 0.5, fill_p: float = 0.5, walk_bps: float = 1.5) -> None:
        rng = self.rng
        prev_hour = int(self.clock() // H)
        self.clock.advance(dt)
        self.mid *= 1 + rng.gauss(0.0, walk_bps) / 1e4
        for k in list(self.down):
            self.down[k] -= 1
            if self.down[k] <= 0:
                del self.down[k]
                (self.txf if k == "tx" else self.hlf).connected = True
        self.books()
        # a settled hour is read about 20-30 s after it ends
        h = int(self.clock() // H)
        if h != prev_hour or (self.clock() % H) < dt + 1e-9:
            pass
        for hh in range(prev_hour, h + 1):
            ts = hh * 3600
            if ts not in self.hist and self.clock() - ts >= 30.0 and ts <= self.clock():
                self.hist[ts] = self._gap_for(ts)
                self.feed_settled()
        await tick_all(self.ctl)
        # trade prints: through our resting orders now and then, and background trades at the touch
        for ex, feed in ((self.tx, self.txf), (self.hl, self.hlf)):
            if feed is self.txf and "tx" in self.down or feed is self.hlf and "hl" in self.down:
                continue
            for o in [o for o in ex.orders.values() if o.status == "open" and o.tif != "ioc"]:
                if rng.random() < fill_p:
                    q = min(o.size, rng.choice([0.0002, 0.0005, 0.001, 0.003, o.size]))
                    self.trade(feed, o.price + (1.0 if o.is_ask else -1.0), q * 3 + 0.2, not o.is_ask)
            if rng.random() < 0.3:
                bk = feed.books["BTC"]
                if bk.ready and bk.best_bid and bk.best_ask:
                    buy = rng.random() < 0.5
                    px = bk.best_ask if buy else bk.best_bid
                    self.trade(feed, px, rng.choice([0.001, 0.01, 0.03]), buy)
        self.i += 1

    async def settle(self, n: int = 600) -> None:
        """No events: the market walks quietly and every order may fill."""
        self.down.clear()
        self.txf.connected = self.hlf.connected = True
        for _ in range(n):
            await self.tick(fill_p=0.8, walk_bps=0.5)

    # ---------------------------------------------------------------- console (dn_app.handle)
    async def console(self, line: str) -> str:
        self.app.ctl = self.ctl
        return await handle(self.app, line)

    # ---------------------------------------------------------------- the checks
    def problems(self) -> list:
        c, out = self.ctl, []
        tx_u, hl_u = self.tx.pos_units("BTC"), self.hl.pos_units("BTC")
        mid = c.hl.mid("BTC") or self.mid
        tol_u = max(c.hl.specs["BTC"].step, c.tx.specs["BTC"].step) + 1e-9
        dust = max(c.venue_min_usd(c.hl, "BTC"), c.venue_min_usd(c.tx, "BTC")) / mid
        if abs(tx_u + hl_u) > max(tol_u, dust):
            out.append(("legs differ", tx_u, hl_u))
        tracked = set()
        for d in (c.work, c.mhedge, c.hedge_cid, c.unwind_cid):
            tracked |= {v for v in d.values() if v is not None}
        for ex, name in ((self.tx, TX), (self.hl, HEDGE)):
            for o in ex.orders.values():
                if o.cid not in tracked and o.status != "cancelling":
                    out.append(("untracked order", name, o.cid, o.tag, o.status, o.size))
        return out

    def journal(self, kind: str | None = None) -> list[dict]:
        recs = []
        for f in sorted((self.tmp / "logs" / "dn-test").glob("dn-*.jsonl")):
            recs += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()]
        return [r for r in recs if kind is None or r.get("kind") == kind]
