"""Delta-neutral TxFlow points strategy: real TxFlow perp positions, hedged 1:1 on Hyperliquid.

What it does (docs/delta-neutral.md has the why and the numbers). Objective: stay profitable, or lose as little
as possible; points come from holding open interest, not from volume.
  * CARRY FIRST: a market is held only while the funding carry (hedge funding - TxFlow funding, in the held
    direction) pays for a maker round trip over the expected holding time; it is left only when holding costs
    more than leaving. Nothing pays: nothing is held;
  * MAKER-ONLY volume: TxFlow entries and exits are post-only; each TxFlow fill is hedged by a post-only order
    at the Hyperliquid touch, escalated to an IOC only after hedge.maker_wait_s or a hedge.maker_max_adverse_bps
    move, within a daily taker cap;
  * DOWNSIDE CAPS: weekly net-cost budget (breach -> hold-only), pair daily loss stop, 2x leverage, collateral
    kept mostly on the hedge venue, liquidation floors, legging cap;
  * positions are held for hours (`min_hold_h`); there is no volume or points target anywhere.

Who decides what: this script places, hedges, cancels and checks every order, deterministically. LLM agents
only read its status and journal (tools/dn_status.py) and propose config diffs; Jenson approves them.

Safety, in order of precedence (each is enforced in code, see tests/test_dn_*.py):
  STOP file      cancel every resting order on both venues, send nothing else, and say loudly what stays open
  pair loss      combined equity of both legs fell risk.daily_loss_usd since 00:00 UTC: cancel, flatten pairwise
  legging        a naked leg above legging.tolerance_usd for legging.max_s (or a legging.max_gap_bps move):
                 flatten the excess with a reduce-only IOC, then no entries for legging.cooldown_s
  liquidation    either leg closer than liq.reduce_pct to liquidation: halve that market pairwise; entries stop
                 below risk.min_liq_distance_pct; a warning below liq.warn_pct
  outage         a venue's book or account data stale: no new orders there (no TxFlow orders at all while the
                 hedge venue is down); one venue down outage.flatten_after_min: flatten the reachable leg, pause
  gate           every order passes LegRisk.approve (core caps per leg + pair rules); adapters accept nothing else

Two loops (PairController.run): a fast SAFETY loop (STOP, hedging, legging guard, stuck cancels; woken by every
fill) and the MAIN loop (planning, TxFlow orders, liquidation/outage guards, loss halt, tuning). A loop that
fails 5 ticks in a row cancels every resting order and stops the bot for the supervisor to restart.

Self-improvement (docs/delta-neutral.md section 10): loop 1, cost self-tuning inside hard bounds, lives in
dn_tuning.py and runs here when dn.tuning.enabled; loops 2 (weekly points, human-approved) and 3 (hourly
compliance monitor) are outside the bot (tools/dn_weekly.py, tools/dn_status.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..exchange import Exchange, OpResult
from ..journal import Journal
from ..markets import MarketSpec
from ..orders import Cancel, CancelAll, Fill, LiveOrder, Modify, Op, Place, Veto
from ..risk import RiskManager
from .dn_config import turnover
from .dn_risk import LegRisk
from .dn_tuning import Sample, Tuner

log = logging.getLogger("lbot.dn")
TX, HEDGE = "txflow", "hedge"
# Entry blockers that also cancel a resting TxFlow order. The others (a fill being hedged, the basis drifting
# out of its band) only stop NEW orders and modifies: cancelling on every partial fill would churn.
HARD_BLOCKERS = {"txflow-down", "hedge-down", "legging-cooldown", "exiting", "hold-only", "funding-stale",
                 "hedge-no-book",
                 "hedge-book", "hedge-spread", "hedge-leverage", "hedge-liq-distance", "liq-reduce"}


def sgn(x: float) -> int:
    return 1 if x > 0 else (-1 if x < 0 else 0)


# ------------------------------------------------------------------------------------------------ data

class FundingBook:
    """Latest funding per venue and market, in PERCENT PER HOUR (+ = longs pay), and the carry EMA.

    carry(sym) = hedge funding - TxFlow funding: what a long-TxFlow / short-hedge pair earns per hour, in %.
    The EMA is time-weighted (tau `carry.tau_h`) so poll spacing does not matter."""

    def __init__(self, tau_h: float, clock: Callable[[], float]):
        self.tau = tau_h * 3600.0
        self.clock = clock
        self.rate: dict[tuple[str, str], tuple[float, float]] = {}      # (venue, sym) -> (pct_h, at)
        self.ema: dict[str, float] = {}
        self._ema_t: dict[str, float] = {}
        self.sign_since: dict[str, tuple[int, float]] = {}

    def update(self, venue: str, sym: str, pct_h: float, at: float | None = None) -> None:
        self.rate[(venue, sym)] = (pct_h, self.clock() if at is None else at)
        c = self.carry_now(sym)
        if c is None:
            return
        now = self.clock()
        if sym not in self.ema:
            self.ema[sym], self._ema_t[sym] = c, now
        else:
            dt = max(0.0, now - self._ema_t[sym])
            a = 1.0 - math.exp(-dt / self.tau) if self.tau > 0 else 1.0
            self.ema[sym] += a * (c - self.ema[sym])
            self._ema_t[sym] = now
        s = sgn(self.ema[sym])
        if s and self.sign_since.get(sym, (0, 0.0))[0] != s:
            self.sign_since[sym] = (s, now)

    def get(self, venue: str, sym: str) -> float | None:
        r = self.rate.get((venue, sym))
        return r[0] if r else None

    def age(self, sym: str) -> float:
        ts = [self.rate[(v, sym)][1] for v in (TX, HEDGE) if (v, sym) in self.rate]
        return self.clock() - min(ts) if len(ts) == 2 else 1e9

    def carry_now(self, sym: str) -> float | None:
        a, b = self.get(TX, sym), self.get(HEDGE, sym)
        return None if a is None or b is None else b - a

    def carry(self, sym: str) -> float | None:
        return self.ema.get(sym)


class BasisEMA:
    """TxFlow mid / hedge mid - 1, in bps, and its EMA. On 25 Oct both venues' prices sat a steady ~10-13 bps
    apart on all three markets (a quote-currency effect), so trading checks the basis against its own average,
    never against zero."""

    def __init__(self, tau_s: float, warm_s: float, clock: Callable[[], float]):
        self.tau, self.warm_s, self.clock = tau_s, warm_s, clock
        self.ema: dict[str, float] = {}
        self.last: dict[str, float] = {}
        self._t: dict[str, float] = {}
        self._since: dict[str, float] = {}

    def observe(self, sym: str, tx_mid: float, hl_mid: float) -> None:
        b = (tx_mid / hl_mid - 1.0) * 1e4
        now = self.clock()
        self.last[sym] = b
        if sym not in self.ema:
            self.ema[sym], self._t[sym], self._since[sym] = b, now, now
            return
        dt = max(0.0, now - self._t[sym])
        a = 1.0 - math.exp(-dt / self.tau)
        self.ema[sym] += a * (b - self.ema[sym])
        self._t[sym] = now

    def warm(self, sym: str) -> bool:
        return sym in self._since and self.clock() - self._since[sym] >= self.warm_s

    def dev(self, sym: str) -> float | None:
        if sym not in self.ema:
            return None
        return self.last[sym] - self.ema[sym]


# ------------------------------------------------------------------------------------------------ planner

def clamp_weights(raw: dict[str, float], lo: float, hi: float) -> dict[str, float]:
    """Normalise raw scores to weights in [lo, hi] that sum to 1 (raw all zero -> equal weights)."""
    n = len(raw)
    tot = sum(max(v, 0.0) for v in raw.values())
    w = {s: (max(v, 0.0) / tot if tot > 0 else 1.0 / n) for s, v in raw.items()}
    fixed: dict[str, float] = {}
    for _ in range(2 * n + 1):
        free = {s: v for s, v in w.items() if s not in fixed}
        if not free:
            break
        mass = 1.0 - sum(fixed.values())
        ftot = sum(free.values())
        scaled = {s: (v / ftot * mass if ftot > 0 else mass / len(free)) for s, v in free.items()}
        # pin the ones above the cap first (that frees mass for the rest), then the ones below the floor
        over = [s for s, v in scaled.items() if v > hi + 1e-12]
        under = [s for s, v in scaled.items() if v < lo - 1e-12]
        if not over and not under:
            return {**fixed, **scaled}
        for s in (over or under):
            fixed[s] = hi if over else lo
        w = {**fixed, **{s: scaled[s] for s in free if s not in fixed}}
    return {**fixed, **{s: v for s, v in w.items() if s not in fixed}}


@dataclass
class MarketPlan:
    dir: int = 0                      # +1 long TxFlow / short hedge, -1 the reverse, 0 none yet
    usd: float = 0.0                  # target |TxFlow notional|
    units: float = 0.0                # signed TxFlow units to reach (set when the target changes)
    changed_at: float = 0.0           # last time this market's target changed (min hold counts from here)


class Planner:
    """Pure: carry + current plans -> new plans. CARRY FIRST (orchestrator, 25 Oct): a market is held only while
    its funding carry pays for a maker round trip over the expected holding time; nothing pays -> nothing is held.
    No volume or points input exists here on purpose.

      enter   carry in the better direction, net of a round trip amortised over carry.horizon_h, is >= 0
              (after carry.entry_confirm_h of that sign)
      exit    the held direction's carry is below -(one-way exit cost / carry.exit_horizon_h): holding would cost
              more than leaving; confirmed for carry.flip_confirm_h and past the min hold. If the other direction
              then pays, a later plan enters it (a flip is an exit + an entry, each justified on its own)
      size    eligible markets share dn.notional_usd by net carry (alloc.min/max_weight among the eligible);
              a held market is only resized UP into free room, never churned down while it still pays
    """

    def __init__(self, cfg: dict):
        d = cfg["dn"]
        self.markets = list(cfg["markets"])
        self.alloc = d["alloc"]
        self.carry_p = d["carry"]
        self.turn = turnover(cfg)
        self.one_way_pct = one_way_cost_bps(d) / 100.0
        self.horizon_h = float(self.carry_p["horizon_h"])

    def net_rate(self, carry_dir: float) -> float:
        """%/h left after amortising a full round trip (enter + exit, both legs) over the holding horizon."""
        return carry_dir - 2.0 * self.one_way_pct / self.horizon_h

    def exit_threshold(self) -> float:
        return -self.one_way_pct / float(self.carry_p["exit_horizon_h"])

    def decide(self, sym: str, cur: MarketPlan, fb: FundingBook, now: float) -> tuple[int, str]:
        c = fb.carry(sym)
        if c is None:
            return cur.dir, "no-carry"
        best = 1 if c >= 0 else -1
        s, since = fb.sign_since.get(sym, (0, now))
        if cur.dir == 0:
            if self.net_rate(abs(c)) < 0:
                return 0, "carry-too-small"
            if s != best or now - since < self.carry_p["entry_confirm_h"] * 3600:
                return 0, "entry-unconfirmed"
            return best, "enter"
        held = c * cur.dir
        if held >= self.exit_threshold():
            return cur.dir, "hold"
        if s == cur.dir or now - since < self.carry_p["flip_confirm_h"] * 3600:
            return cur.dir, "exit-unconfirmed"
        if now - cur.changed_at < self.turn["min_hold_h"] * 3600:
            return cur.dir, "exit-min-hold"
        return 0, "exit"

    def weights(self, dirs: dict[str, int], fb: FundingBook,
                cost_adj: dict[str, float] | None = None) -> dict[str, float]:
        """Weights among the markets with a direction; others get 0. cost_adj (loop 1, %/h) is each market's
        measured trading cost relative to the others, subtracted from its net carry."""
        live = [s for s in self.markets if dirs.get(s)]
        if not live:
            return {s: 0.0 for s in self.markets}
        hi = self.alloc["max_weight"]
        if self.alloc["mode"] == "equal":
            w = {s: min(hi, 1.0 / len(live)) for s in live}
        else:
            score = {s: max(self.net_rate((fb.carry(s) or 0.0) * dirs[s]) - (cost_adj or {}).get(s, 0.0), 0.0)
                     for s in live}
            if self.alloc["mode"] == "best":
                b = max(live, key=lambda s: score[s])
                w = {b: hi}
            elif len(live) * hi < 1.0:                     # too few markets to place it all: each gets the cap
                w = {s: hi for s in live}
            else:
                w = clamp_weights(score, min(self.alloc["min_weight"], 1.0 / len(live)), hi)
        return {s: w.get(s, 0.0) for s in self.markets}

    def plan(self, plans: dict[str, MarketPlan], fb: FundingBook, total_usd: float, now: float,
             last_rebalance: float | None, mids: dict[str, float], cost_adj: dict[str, float] | None = None,
             hold_only: bool = False) -> tuple[dict[str, MarketPlan], list[str], bool]:
        """Returns (new plans, reasons, rebalanced). Hold-only (budget or taker cap hit): exits only."""
        reasons: list[str] = []
        dirs, why = {}, {}
        for s in self.markets:
            dirs[s], why[s] = self.decide(s, plans[s], fb, now)
            if hold_only and why[s] == "enter":
                dirs[s], why[s] = 0, "hold-only"
        w = self.weights(dirs, fb, cost_adj)
        every = self.turn["rebalance_every_h"]
        due = last_rebalance is None or (every is not None and now - last_rebalance >= every * 3600)
        out = {s: MarketPlan(p.dir, p.usd, p.units, p.changed_at) for s, p in plans.items()}
        held = sum(p.usd for p in out.values() if p.dir)
        rebalanced = False
        for s in self.markets:
            p, mid = out[s], mids.get(s)
            if not mid:
                continue
            if why[s] == "exit":
                held -= p.usd
                out[s] = MarketPlan(0, 0.0, 0.0, now)
                reasons.append(f"{s}:exit (carry {fb.carry(s):+.5f}%/h)")
                continue
            if why[s] == "enter":
                want = min(total_usd * w[s], max(total_usd - held, 0.0))
                if want >= self.alloc["rebalance_min_usd"]:
                    out[s] = MarketPlan(dirs[s], want, dirs[s] * want / mid, now)
                    held += want
                    reasons.append(f"{s}:enter->{'L' if dirs[s] > 0 else 'S'}${want:.0f}")
                continue
            if p.dir and due and not hold_only and now - p.changed_at >= self.turn["min_hold_h"] * 3600:
                room = max(total_usd - held, 0.0)
                want = min(total_usd * w[s], p.usd + room)
                if want - p.usd >= self.alloc["rebalance_min_usd"]:       # only UP, into free room
                    held += want - p.usd
                    out[s] = MarketPlan(p.dir, want, p.dir * want / mid, now)
                    reasons.append(f"{s}:resize->${want:.0f}")
                    rebalanced = True
            if why[s] not in ("hold", "no-carry") and not (why[s] == "carry-too-small" and not p.dir):
                reasons.append(f"{s}:{why[s]}")
        if held > total_usd * 1.001:                               # caps shrank (equity fell): scale down
            k = total_usd / held
            for s, p in out.items():
                if p.dir and mids.get(s):
                    out[s] = MarketPlan(p.dir, p.usd * k, p.units * k, now)
            reasons.append(f"scaled to cap x{k:.2f}")
        return out, reasons, due and (rebalanced or last_rebalance is None)


def one_way_cost_bps(d: dict) -> float:
    """Planning cost of moving $1 of notional one way on BOTH legs: TxFlow maker + the expected hedge cost
    (maker, with hedge.taker_share of fills escalated to a taker IOC + slippage) + legging."""
    c = d["costs_bps"]
    share = float(c.get("hedge_taker_share", 1.0)) if d["hedge"].get("mode") == "maker_first" else 1.0
    hedge = share * (c["hl_taker"] + c["hl_slip"]) + (1 - share) * c["hl_maker"]
    return c["tx_maker"] + hedge + c["legging"]


# ------------------------------------------------------------------------------------------------ legs

@dataclass
class Leg:
    name: str                          # "txflow" | "hedge"
    exchange: Exchange
    feed: object                       # books, specs (LighterFeed surface)
    specs: dict[str, MarketSpec]
    risk: LegRisk
    paper: bool = False
    funding_paid: float = 0.0          # paper: funding booked by the ledger (live: inside exchange equity)
    breaches: deque = field(default_factory=lambda: deque(maxlen=20))
    down_since: float | None = None

    def book(self, sym: str):
        return self.feed.books[sym]

    def mid(self, sym: str) -> float | None:
        return self.feed.books[sym].mid

    def equity(self) -> float | None:
        e = self.exchange.equity()
        return None if e is None else e + (self.funding_paid if self.paper else 0.0)


class LegView:
    """RiskView for one leg (what the core gate reads)."""

    def __init__(self, ctl: "PairController", leg: Leg):
        self.ctl, self.leg = ctl, leg

    def now(self) -> float:
        return self.ctl.clock()

    def fair(self, sym: str) -> float | None:
        return self.leg.mid(sym)

    def touch(self, sym: str, sell: bool) -> float | None:
        bk = self.leg.book(sym)
        return bk.best_bid if sell else bk.best_ask

    def mark(self, sym: str) -> float | None:
        return self.leg.mid(sym)

    def pos_units(self, sym: str) -> float:
        return self.leg.exchange.pos_units(sym)

    def live_orders(self, sym: str | None = None) -> list[LiveOrder]:
        return self.leg.exchange.live_orders(sym)

    def equity(self) -> float | None:
        return self.leg.equity()

    def liq_distance_pct(self, sym: str) -> float | None:
        return self.leg.exchange.liq_distance_pct(sym)

    def guard_reasons(self, sym: str) -> list[str]:
        return self.ctl.book_problems(self.leg, sym)

    def order(self, cid: int) -> LiveOrder | None:
        return self.leg.exchange.order(cid)


class PairRiskView:
    """RiskView over both legs for the pair-level RiskManager (daily loss, pause, rebase)."""

    def __init__(self, ctl: "PairController"):
        self.ctl = ctl

    def now(self):
        return self.ctl.clock()

    def fair(self, sym):
        return None

    def mark(self, sym):
        return None

    def pos_units(self, sym):
        return abs(self.ctl.tx.exchange.pos_units(sym)) + abs(self.ctl.hl.exchange.pos_units(sym))

    def live_orders(self, sym=None):
        return self.ctl.tx.exchange.live_orders(sym) + self.ctl.hl.exchange.live_orders(sym)

    def equity(self):
        return self.ctl.pair_equity()

    def liq_distance_pct(self, sym):
        return None

    def guard_reasons(self, sym):
        return []

    def order(self, cid):
        return None


# ------------------------------------------------------------------------------------------------ ledger

def epoch_start(t: float) -> float:
    """TxFlow points epochs run Monday 00:00 UTC to Monday 00:00 UTC."""
    d = datetime.fromtimestamp(t, timezone.utc)
    midnight = d.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.timestamp() - d.weekday() * 86400


@dataclass
class Ledger:
    """Points inputs and costs, per epoch. Points themselves are TxFlow's secret; we record what feeds them
    (volume, open interest, activity, fees, TVL) and what they cost."""
    epoch: float = 0.0
    tx_volume: float = 0.0
    tx_maker_volume: float = 0.0
    tx_fees: float = 0.0
    tx_fills: int = 0
    hl_volume: float = 0.0
    hl_fees: float = 0.0
    hl_fills: int = 0
    funding_tx: float = 0.0            # + = received
    funding_hl: float = 0.0
    legging_cost: float = 0.0          # hedge price vs the TxFlow fills it hedged, net of the basis EMA
    oi_usd_h: float = 0.0              # integral of |TxFlow notional| over time (USD x hours)
    tvl_usd_h: float = 0.0             # integral of TxFlow equity over time
    hours: float = 0.0
    hours_in_market: float = 0.0
    forced_flattens: int = 0
    maker_edge_usd: float = 0.0        # maker fills vs the mid at the fill (the spread we earned)
    maker_hedge_usd: float = 0.0       # hedge notional filled as maker / as taker (the taker cap counts the latter)
    taker_hedge_usd: float = 0.0
    start_equity: float | None = None  # pair equity when the epoch began (transfers adjust it via `rebase`)
    pnl_usd: float = 0.0               # pair equity now - start_equity: the scorecard's net P&L
    days_traded: set = field(default_factory=set)

    def as_dict(self) -> dict:
        d = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items() if k != "days_traded"}
        d["days_traded"] = sorted(self.days_traded)
        d["avg_oi_usd"] = round(self.oi_usd_h / self.hours, 2) if self.hours else 0.0
        d["cost_usd"] = round(self.tx_fees + self.hl_fees + self.legging_cost - self.funding_tx - self.funding_hl, 4)
        d["funding_usd"] = round(self.funding_tx + self.funding_hl, 4)
        return d


# ------------------------------------------------------------------------------------------------ controller

@dataclass
class TxPiece:
    """A TxFlow fill not yet hedged (FIFO per market): feeds the legging cost and the tuner's samples."""
    units: float               # signed
    px: float
    fee: float                 # USD, for these units
    t: float
    wait_s: float | None       # order placed -> filled
    arm: float                 # entry.offset_ticks in force


class PairController:
    def __init__(self, cfg: dict, mode: str, tx: Leg, hl: Leg, journal: Journal, pair_risk: RiskManager,
                 funding: FundingBook, clock: Callable[[], float] = time.time, state_path: Path | None = None,
                 tuning_path: Path | None = None, account: str | None = None):
        self.cfg, self.mode, self.tx, self.hl, self.journal = cfg, mode, tx, hl, journal
        self.d = cfg["dn"]
        self.markets = list(cfg["markets"])
        self.clock = clock
        self.fb = funding
        e = self.d["entry"]
        self.basis = BasisEMA(e["basis_tau_s"], e["basis_warm_s"], clock)
        self.planner = Planner(cfg)
        self.tuner = Tuner(self.d, enabled=bool(self.d["tuning"]["enabled"]), clock=clock, journal=journal,
                           state_path=tuning_path)
        self.plans = {s: MarketPlan() for s in self.markets}
        self.last_plan = 0.0
        self.last_rebalance: float | None = None
        self.pair_risk = pair_risk
        pair_risk.view = PairRiskView(self)
        for leg in (tx, hl):
            leg.risk.view = LegView(self, leg)
            leg.risk.pair = self
        self.account = account.lower() if account else None    # testnet/live: our TxFlow account (self-trade check)
        self.work: dict[str, int | None] = {s: None for s in self.markets}       # resting TxFlow order per market
        self.placed: dict[int, tuple[float, float]] = {}                           # cid -> (placed at, offset arm)
        self.hedge_cid: dict[str, int | None] = {s: None for s in self.markets}  # Hyperliquid IOC in flight
        self.mhedge: dict[str, int | None] = {s: None for s in self.markets}     # resting maker hedge
        self.hold_only: dict | None = None             # {"reason", "until"}: no entries/increases until then
        self.taker_day: list = ["", 0.0]               # [UTC day, taker hedge notional that day]
        self.hedge_at: dict[str, float] = {s: 0.0 for s in self.markets}
        self.hedge_touch: dict[int, float] = {}                                    # hedge cid -> touch at send
        self._stale_hedge_logged: set[int] = set()
        self.unwind_cid: dict[tuple[str, str], int | None] = {}
        self._unwind_busy: set[tuple[str, str]] = set()           # an unwind send is being awaited (audit-2 N3)
        self.unwind_at: dict[tuple[str, str], float] = {}
        self._send_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self.mono: Callable[[], float] = time.monotonic   # heartbeats: a wall-clock jump is not a stall
        self.beat: dict[str, float] = {"safety": self.mono(), "main": self.mono()}
        self._restored_down: dict[str, float] = {}
        self._stall_logged = 0.0
        self.naked_since: dict[str, float | None] = {s: None for s in self.markets}
        self.naked_ref: dict[str, float | None] = {s: None for s in self.markets}
        self.cooldown_until = 0.0
        self.liq_reduce: dict[str, float] = {}           # sym -> |TxFlow units| to get down to
        self._liq_done: dict[str, float] = {}
        self.exit_all = False                            # console `exit` / loss halt: targets 0 until `resume`
        self.urgent_flatten = False                      # outage flatten (paused until `resume`)
        self.flattening = False                          # main loop: a flatten is in progress (hedges reduce only)
        self.stopped = False                             # STOP handled (cancels sent)
        self.disabled: set[str] = set()
        self.ledger = Ledger(epoch=epoch_start(clock()))
        self.ledgers: list[dict] = []
        self.pieces: dict[str, deque[TxPiece]] = {s: deque() for s in self.markets}
        self._cid = int(clock() * 1000) * 100
        self._last_tick = clock()
        self._last_status = 0.0
        self._last_ledger_write = 0.0
        self._funding_hour: int | None = None
        self._vetoes: dict[str, float] = {}
        self._liq_warned: dict[tuple[str, str], float] = {}
        self._was_loss_halted = False
        self.wake = asyncio.Event()
        self.state_path = state_path
        self.errors = 0
        self.fatal: str | None = None
        self._stop_req = False
        self._closing = False
        tx.exchange.on_fill = lambda f: self.on_fill(tx, f)
        hl.exchange.on_fill = lambda f: self.on_fill(hl, f)
        self._load_state()

    # ------------------------------------------------------------------ ids, state
    def next_cid(self) -> int:
        self._cid = max(self._cid + 1, int(self.clock() * 1000) * 100)
        return self._cid

    def _load_state(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8"))
            for s, p in (d.get("plans") or {}).items():
                if s in self.plans:
                    self.plans[s] = MarketPlan(int(p["dir"]), float(p["usd"]), float(p["units"]), float(p["changed_at"]))
            self.last_rebalance = d.get("last_rebalance")
            self.cooldown_until = float(d.get("cooldown_until", 0.0))
            self.exit_all = bool(d.get("exit_all", False))
            self.disabled = set(d.get("disabled") or [])
            self.hold_only = d.get("hold_only")
            self.taker_day = list(d.get("taker_day") or ["", 0.0])
            self._restored_down = {k: float(v) for k, v in (d.get("down_since") or {}).items()
                                   if v and self.clock() - float(v) < 2 * 3600}   # older: stale (audit-3 L2)
            L = d.get("ledger") or {}
            if L.get("epoch") == self.ledger.epoch:         # same points epoch: keep counting (audit-2 N9)
                for k, v in L.items():
                    if k == "days_traded":
                        self.ledger.days_traded = set(v)
                    elif hasattr(self.ledger, k) and k not in ("avg_oi_usd", "cost_usd"):
                        setattr(self.ledger, k, v)
            if d.get("paused"):                          # a kill / STOP / outage pause survives a restart
                self.pair_risk.paused = str(d["paused"])
                self.pair_risk.flatten = bool(d.get("flatten", False))
            log.info("dn state restored from %s: %s paused=%s", self.state_path,
                     {s: p.__dict__ for s, p in self.plans.items()}, self.pair_risk.paused)
        except (OSError, ValueError, KeyError, TypeError):
            log.exception("dn state file unreadable: starting from the venues' positions, PAUSED")
            self.pair_risk.paused = "dn state file unreadable: check positions, then `resume`"

    def save_state(self) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"plans": {s: p.__dict__ for s, p in self.plans.items()},
                                       "last_rebalance": self.last_rebalance, "cooldown_until": self.cooldown_until,
                                       "exit_all": self.exit_all, "disabled": sorted(self.disabled),
                                       "paused": self.pair_risk.paused, "flatten": self.pair_risk.flatten,
                                       "down_since": {l.name: l.down_since for l in (self.tx, self.hl)},
                                       "hold_only": self.hold_only, "taker_day": self.taker_day,
                                       "ledger": self.ledger.as_dict()}),
                           encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError:
            log.exception("could not persist dn state")

    def sync_plans_to_positions(self) -> None:
        """At start: the venues' positions are the truth. A market held in the opposite direction to the saved
        plan (or with no plan) adopts the held direction; min hold restarts from now."""
        now = self.clock()
        for s in self.markets:
            u = self.tx.exchange.pos_units(s)
            p = self.plans[s]
            if u and sgn(u) != p.dir:
                mid = self.tx.mid(s) or 0.0
                self.plans[s] = MarketPlan(sgn(u), abs(u) * mid, u, now)
                log.warning("dn: %s held %+.6f on TxFlow; plan adopts it", s, u)

    # ------------------------------------------------------------------ pair views (PairView for LegRisk)
    def net_units(self, sym: str) -> float:
        """As if every hedge we have working (an IOC in flight, a resting maker hedge, incl. one being cancelled)
        filled: a second hedge that would overshoot is refused by the gate."""
        mk = self.maker_hedge(sym)
        mku = 0.0 if mk is None else (-mk.size if mk.is_ask else mk.size)
        return (self.tx.exchange.pos_units(sym) + self.hl.exchange.pos_units(sym) + self._hedge_inflight_units(sym)
                + mku)

    def maker_hedge(self, sym: str) -> LiveOrder | None:
        cid = self.mhedge.get(sym)
        o = self.hl.exchange.order(cid) if cid is not None else None
        if cid is not None and o is None:
            self.mhedge[sym] = None
        return o

    def _live_hedge(self, sym: str) -> LiveOrder | None:
        """The in-flight hedge IOC, unless it has been 'in flight' implausibly long (an IOC never rests): then it
        is reported once and ignored, so a ghost order cannot block hedging forever (audit H2)."""
        cid = self.hedge_cid.get(sym)
        o = self.hl.exchange.order(cid) if cid is not None else None
        if o is None:
            return None
        if self.clock() - self.hedge_at[sym] > self.d["hedge"]["stale_s"]:
            if cid not in self._stale_hedge_logged:
                self._stale_hedge_logged.add(cid)
                log.critical("hedge %s on %s still 'in flight' after %.0f s: ignoring it; check the venue", cid, sym,
                             self.clock() - self.hedge_at[sym])
                self.journal.write("stale_hedge", sym=sym, cid=cid)
            return None
        return o

    def _hedge_inflight_units(self, sym: str) -> float:
        o = self._live_hedge(sym)
        if o is None:
            return 0.0
        return -o.size if o.is_ask else o.size

    def venue_up(self, leg: Leg) -> bool:
        return leg.down_since is None

    def unwind_live(self, leg: Leg, sym: str) -> bool:
        key = (leg.name, sym)
        if key in self._unwind_busy:
            return True
        cid = self.unwind_cid.get(key)
        if cid is None or leg.exchange.order(cid) is None:
            return False
        age = self.clock() - self.unwind_at.get(key, self.clock())
        if age > self.d["hedge"]["stale_s"]:            # an IOC never rests: a lost answer must not block (audit-3)
            if cid not in self._stale_hedge_logged:
                self._stale_hedge_logged.add(cid)
                log.critical("unwind %s on %s %s still 'in flight' after %.0f s: ignoring it", cid, leg.name, sym, age)
                self.journal.write("stale_unwind", leg=leg.name, sym=sym, cid=cid)
            return False
        return True

    def hedge_busy(self, sym: str) -> bool:
        if self._live_hedge(sym) is not None:
            return True
        unsettled = getattr(self.hl.exchange, "unsettled", None)
        return bool(unsettled and unsettled(sym))

    def tx_unsettled(self, sym: str) -> bool:
        fn = getattr(self.tx.exchange, "unsettled", None)
        return bool(fn and fn(sym))

    def naked_usd(self, sym: str) -> float:
        mid = self.hl.mid(sym) or self.tx.mid(sym) or 0.0
        return abs(self.tx.exchange.pos_units(sym) + self.hl.exchange.pos_units(sym)) * mid

    def leg_gross(self, leg: Leg) -> float:
        return sum(abs(leg.exchange.pos_units(s)) * (leg.mid(s) or 0.0) for s in self.markets)

    def hedge_room_ok(self, sym: str, add_usd: float) -> str | None:
        eq = self.hl.equity()
        if eq is None or eq <= 0:
            return "no-equity"
        if (self.leg_gross(self.hl) + add_usd) / eq > self.d["hedge"]["leverage_cap"] + 1e-9:
            return "leverage"
        ld = self.hl.exchange.liq_distance_pct(sym)
        if ld is not None and ld < self.d["liq"]["reduce_pct"]:
            return "liq-distance"
        return None

    def entry_blockers(self, sym: str, units: float) -> list[str]:
        out = []
        if not self.venue_up(self.tx):
            out.append("txflow-down")
        if not self.venue_up(self.hl):
            out.append("hedge-down")
        if self.clock() < self.cooldown_until:
            out.append("legging-cooldown")
        if self.exit_all or self.urgent_flatten or self.flattening or self._closing:
            out.append("exiting")
        if self.hold_only:
            out.append("hold-only")
        if self.fb.age(sym) > self.d["funding"]["stale_s"]:
            out.append("funding-stale")
        if not self.basis.warm(sym):
            out.append("basis-cold")
        else:
            dev = self.basis.dev(sym)
            if dev is None or abs(dev) > self.d["entry"]["basis_band_bps"]:
                out.append("basis-off")
        if self.naked_usd(sym) > self.d["legging"]["tolerance_usd"]:
            out.append("naked-leg")
        if self.hedge_busy(sym):
            out.append("hedge-in-flight")
        if self.tx_unsettled(sym):
            out.append("txflow-unsettled")             # a TxFlow send's outcome is unknown: wait for the adapter
        bk = self.hl.book(sym)
        mid = bk.mid
        if mid is None:
            out.append("hedge-no-book")
        else:
            if self.book_problems(self.hl, sym):
                out.append("hedge-book")
            sp = bk.spread_bps
            if sp is not None and sp > self.d["hedge"]["max_spread_bps"]:
                out.append("hedge-spread")                  # a hedge IOC could not fill within its limit (audit M2)
            eq = self.hl.equity()
            gross = self.leg_gross(self.hl) + abs(units) * mid
            if eq is None or eq <= 0 or gross / eq > self.cfg["risk"]["leverage_cap"] + 1e-9:
                out.append("hedge-leverage")
            ld = self.hl.exchange.liq_distance_pct(sym)
            if ld is not None and ld < self.cfg["risk"]["min_liq_distance_pct"]:
                out.append("hedge-liq-distance")
        if self.liq_reduce:
            out.append("liq-reduce")
        return out

    def exit_blockers(self, sym: str) -> list[str]:
        out = []
        if not self.venue_up(self.tx):
            out.append("txflow-down")
        if not self.venue_up(self.hl):
            out.append("hedge-down")
        if self.naked_usd(sym) > self.d["legging"]["tolerance_usd"]:
            out.append("naked-leg")
        if self.hedge_busy(sym):
            out.append("hedge-in-flight")
        if self.tx_unsettled(sym):
            out.append("txflow-unsettled")
        sp = self.hl.book(sym).spread_bps
        if sp is not None and sp > self.d["hedge"]["max_spread_bps"]:
            out.append("hedge-spread")
        return out

    def book_problems(self, leg: Leg, sym: str) -> list[str]:
        bk = leg.book(sym)
        out = []
        if not bk.ready:
            out.append("book-not-ready")
            return out
        if self.clock() - bk.updated > self.d["outage"]["book_stale_s"]:
            out.append("book-stale")
        if not self.venue_up(leg):
            out.append(f"{leg.name}-down")
        if bk.crossed:
            out.append("book-crossed")
        sp = bk.spread_bps
        if sp is not None and sp > self.cfg["risk"]["max_spread_bps"]:
            out.append("spread-blowout")
        return out

    # ------------------------------------------------------------------ equity
    def pair_equity(self) -> float | None:
        a, b = self.tx.equity(), self.hl.equity()
        return None if a is None or b is None else a + b

    # ------------------------------------------------------------------ fills
    def on_fill(self, leg: Leg, f: Fill) -> None:
        now = self.clock()
        self._roll_epoch(now)
        L = self.ledger
        notional = f.price * f.size
        signed = -f.size if f.is_ask else f.size
        if f.maker and f.mid:                            # the spread a maker fill earned against the mid
            L.maker_edge_usd += f.size * ((f.mid - f.price) if not f.is_ask else (f.price - f.mid))
        if leg is self.tx:
            L.tx_volume += notional
            L.tx_fees += f.fee_usd
            L.tx_fills += 1
            if f.maker:
                L.tx_maker_volume += notional
            L.days_traded.add(datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d"))
            placed = self.placed.get(f.cid)                 # the arm in force when the order was PRICED (N8b)
            self._add_piece(f.symbol, TxPiece(signed, f.price, f.fee_usd, now,
                                              None if placed is None else now - placed[0],
                                              self.d["entry"]["offset_ticks"] if placed is None else placed[1]))
        else:
            L.hl_volume += notional
            L.hl_fees += f.fee_usd
            L.hl_fills += 1
            if f.maker:
                L.maker_hedge_usd += notional
            else:
                L.taker_hedge_usd += notional
            self._hedged(f, signed, now)
        self.journal.write("fill", leg=leg.name, sym=f.symbol, side="sell" if f.is_ask else "buy", px=f.price,
                           sz=f.size, fee=round(f.fee_usd, 6), maker=f.maker, cid=f.cid,
                           pos=leg.exchange.pos_units(f.symbol))
        self.wake.set()

    def _add_piece(self, sym: str, p: TxPiece) -> None:
        """A TxFlow fill against older unhedged fills of the other sign nets with them first (no hedge needed)."""
        q = self.pieces[sym]
        while q and p.units and sgn(q[0].units) != sgn(p.units):
            head = q[0]
            take = min(abs(head.units), abs(p.units))
            frac_h, frac_p = take / abs(head.units), take / abs(p.units)
            head_fee, p_fee = head.fee * frac_h, p.fee * frac_p
            head.units -= sgn(head.units) * take
            head.fee -= head_fee
            p.units -= sgn(p.units) * take
            p.fee -= p_fee
            if abs(head.units) < 1e-12:
                q.popleft()
        if abs(p.units) > 1e-12:
            q.append(p)

    def _hedged(self, f: Fill, signed: float, now: float) -> None:
        """A hedge fill covers the oldest unhedged TxFlow fills of the other sign: book the legging cost (hedge
        price vs the TxFlow price at the basis EMA) and give the tuner one cost sample."""
        q = self.pieces[f.symbol]
        left = abs(signed)
        b = self.basis.ema.get(f.symbol, 0.0)
        cost = tx_fee = notional = 0.0
        first_t = waits = arm = None
        while q and left > 1e-12 and sgn(q[0].units) != sgn(signed):
            head = q[0]
            take = min(abs(head.units), left)
            fair_hl = head.px / (1 + b / 1e4)
            cost += take * (fair_hl - f.price) if f.is_ask else take * (f.price - fair_hl)
            share = take / abs(head.units)
            tx_fee += head.fee * share
            head.fee -= head.fee * share
            notional += take * f.price
            first_t = head.t if first_t is None else first_t
            arm = head.arm if arm is None else arm
            if head.wait_s is not None:
                waits = (waits or []) + [head.wait_s]
            head.units -= sgn(head.units) * take
            left -= take
            if abs(head.units) < 1e-12:
                q.popleft()
        if notional <= 0:
            return                                       # an unwind or a closing hedge with nothing to match
        self.ledger.legging_cost += cost
        touch = self.hedge_touch.get(f.cid)             # every fill of the IOC is sampled, not just the first (N8c)
        slip = None
        if touch:
            slip = (touch - f.price) / touch * 1e4 if f.is_ask else (f.price - touch) / touch * 1e4
        hl_fee = f.fee_usd * (notional / (f.price * f.size)) if f.size else 0.0
        self.tuner.observe(Sample(now, f.symbol, notional, tx_fee + hl_fee + cost, now - first_t, slip,
                                  sum(waits) / len(waits) if waits else None, arm))

    def unhedged_vwap(self, sym: str, sign: int) -> float | None:
        u = c = 0.0
        for p in self.pieces[sym]:
            if sgn(p.units) == sign:
                u += abs(p.units)
                c += abs(p.units) * p.px
        return c / u if u else None

    def on_tape(self, sym: str, trades: list) -> None:
        """Testnet/live: a public TxFlow trade with OUR account on both sides would be a self-trade (TxFlow
        Points Terms 3.1). The gate is built so it cannot happen; if it ever does, stop adding risk and say so."""
        if not self.account:
            return
        for t in trades:
            a, b = str(getattr(t, "ask_account", "")).lower(), str(getattr(t, "bid_account", "")).lower()
            if a == b == self.account:
                log.critical("SELF-TRADE on TxFlow %s (trade %s): pausing", sym, getattr(t, "trade_id", "?"))
                self.journal.write("self_trade", sym=sym, trade=getattr(t, "trade_id", None),
                                   px=getattr(t, "price", None), sz=getattr(t, "size", None))
                self.pair_risk.paused = "self-trade seen on TxFlow: investigate, then `resume`"
                self.save_state()

    # ------------------------------------------------------------------ order plumbing
    def _veto_note(self, leg: Leg, op: Op, v: Veto) -> None:
        key = f"{leg.name}:{getattr(op, 'symbol', '')}:{v.reason}"
        now = self.clock()
        if now - self._vetoes.get(key, 0.0) > 60:
            self._vetoes[key] = now
            log.info("veto %s %s %s", leg.name, getattr(op, "tag", type(op).__name__), v.reason)
            self.journal.write("veto", leg=leg.name, op=type(op).__name__, sym=getattr(op, "symbol", None),
                               tag=getattr(op, "tag", None), reason=v.reason)

    def _lock_for(self, leg: Leg, sym: str) -> asyncio.Lock:
        k = (leg.name, sym)
        if k not in self._send_locks:
            self._send_locks[k] = asyncio.Lock()
        return self._send_locks[k]

    async def send(self, leg: Leg, ops: list[Op]) -> list[OpResult | None]:
        """Approve each op (vetoes are logged and skipped), submit the approved ones in one batch.
        Returns one result per op (None = vetoed). Places and modifies of one market on one leg are sent one
        batch at a time, so a second order is approved only after the first is on the adapter's books (the gate
        can then see it for self-cross; audit 2). Once the bot is closing, only cancels, hedges and unwinds go."""
        syms = sorted({op.symbol for op in ops if isinstance(op, (Place, Modify))})
        locks = [self._lock_for(leg, s) for s in syms]
        for lk in locks:
            await lk.acquire()
        try:
            return await self._send_locked(leg, ops)
        finally:
            for lk in reversed(locks):
                lk.release()

    async def _send_locked(self, leg: Leg, ops: list[Op]) -> list[OpResult | None]:
        approved, idx = [], []
        for i, op in enumerate(ops):
            if self._closing and isinstance(op, (Place, Modify)) and getattr(op, "tag", None) not in ("hedge", "unwind"):
                continue
            try:
                approved.append(leg.risk.approve(op, approved))
                idx.append(i)
            except Veto as v:
                self._veto_note(leg, op, v)
        out: list[OpResult | None] = [None] * len(ops)
        if not approved:
            return out
        try:
            rep = await leg.exchange.submit(approved)
        except Exception:  # noqa: BLE001 - one failed send must not kill the loop
            log.exception("%s submit failed", leg.name)
            self.errors += 1
            return out
        if rep.rate_limited:
            leg.breaches.append(self.clock())
            n = sum(1 for t in leg.breaches if self.clock() - t < 600)
            leg.risk.note_rate_breach(n)
        for i, r in zip(idx, rep.results):
            out[i] = r
            op = ops[i]
            if isinstance(op, (Place, Modify)):
                self.journal.write("order", leg=leg.name, op=type(op).__name__, sym=op.symbol,
                                   tag=getattr(op, "tag", None), side="sell" if op.is_ask else "buy",
                                   px=op.price, sz=op.size, cid=op.cid, ok=r.ok, detail=r.detail,
                                   reduce_only=getattr(op, "reduce_only", None), tif=getattr(op, "tif", None))
        return out

    async def cancel_all(self, why: str) -> None:
        for leg in (self.tx, self.hl):
            if leg.exchange.live_orders():
                await self.send(leg, [CancelAll(None)])
        for s in self.markets:
            self.work[s] = None
        self.journal.write("cancel_all", why=why)

    # ------------------------------------------------------------------ the loops
    async def run(self) -> None:
        """Two loops. The SAFETY loop (every safety_tick_s, and at once after any fill) only protects the pair:
        STOP, hedging, the legging guard and stuck cancels. The MAIN loop plans and places TxFlow orders. A slow
        TxFlow send in the main loop therefore never delays a hedge or the STOP check (audit M4). A loop whose
        ticks keep failing cancels every resting order and stops the bot, so the supervisor restarts it (M1)."""
        safety = asyncio.create_task(self._loop("safety", self.safety_tick, self.d["safety_tick_s"], self.wake),
                                     name="dn-safety")
        try:
            await self._loop("main", self.tick, self.d["tick_s"], None)
        finally:
            self._stop_req = True
            self.wake.set()
            try:
                await asyncio.wait_for(asyncio.shield(safety), 12.0)   # finish an in-flight send (audit-3 L3)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001
                pass
            safety.cancel()
            await asyncio.gather(safety, return_exceptions=True)

    async def _loop(self, name: str, fn, period: float, wake: asyncio.Event | None) -> None:
        consecutive = 0
        while not self._stop_req:
            if wake is not None:
                try:
                    await asyncio.wait_for(wake.wait(), timeout=period)
                except asyncio.TimeoutError:
                    pass
                wake.clear()
            else:
                await asyncio.sleep(period)
            if self._stop_req:
                break
            failed = await fn()
            consecutive = consecutive + 1 if failed else 0
            if consecutive >= 5:
                self.fatal = f"{name} loop failed 5 ticks in a row"
                log.critical("FATAL: %s: cancelling every resting order and stopping (the supervisor restarts)",
                             self.fatal)
                try:
                    await self.cancel_all(self.fatal)
                except Exception:  # noqa: BLE001
                    log.exception("emergency cancel failed")
                self.request_stop()
                break

    async def _stage(self, name: str, fn, *args) -> bool:
        """Run one stage; an exception is logged and reported as a failure, never propagated."""
        try:
            r = fn(*args)
            if asyncio.iscoroutine(r):
                await r
            return True
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            self.errors += 1
            log.exception("dn stage %s failed", name)
            return False

    def request_stop(self) -> None:
        self._stop_req = True
        self._closing = True
        self.wake.set()

    async def drain(self, timeout_s: float = 5.0) -> None:
        """Shutdown: after the cancels went out, keep hedging (only) until no TxFlow order rests and no market is
        naked, for at most `timeout_s` (a fill that lands while the cancels travel is hedged, audit-2 N10)."""
        deadline = time.monotonic() + timeout_s
        tol = self.d["legging"]["tolerance_usd"]
        while time.monotonic() < deadline:
            try:
                await asyncio.wait_for(self.safety_tick(), max(0.5, deadline - time.monotonic()))
            except asyncio.TimeoutError:
                break
            if not self.tx.exchange.live_orders() and all(self.naked_usd(s) <= tol for s in self.markets):
                return
            await asyncio.sleep(0.25)
        log.warning("shutdown drain timed out: orders %s, naked %s", len(self.tx.exchange.live_orders()),
                    {s: round(self.naked_usd(s), 2) for s in self.markets})

    async def safety_tick(self) -> bool:
        """Returns True when a stage failed."""
        now = self.clock()
        self.beat["safety"] = self.mono()
        ok = await self._stage("advance", self._advance, now)
        ok &= await self._stage("health", self._update_health, now)
        try:
            stop = self.tx.risk.stop_file()
        except Exception:  # noqa: BLE001 - cannot read the folder: treat as STOP
            stop = True
        if stop:
            ok &= await self._stage("stop", self._on_stop)
            return not ok
        if self.stopped:
            self.stopped = False
            log.warning("STOP file gone: the bot stays paused until `resume`")
            self.pair_risk.paused = self.pair_risk.paused or "STOP file was present: `resume` when ready"
            self._sync_halts()
            self.save_state()
        for s in self.markets:
            ok &= await self._stage(f"hedge {s}", self._hedge, s, now)
        for s in self.markets:
            ok &= await self._stage(f"legging {s}", self._legging_guard, s, now)
        ok &= await self._stage("stuck-cancels", self._stuck_cancels, now)   # last: never delays a hedge
        return not ok

    async def tick(self) -> bool:
        """The main loop's tick. Returns True when a stage failed."""
        now = self.clock()
        try:
            stop = self.tx.risk.stop_file()
        except Exception:  # noqa: BLE001
            stop = True
        if stop or self.stopped:
            return False                                 # the safety loop owns STOP
        self.beat["main"] = self.mono()
        lag = self.beat["main"] - self.beat["safety"]
        if lag > 3.0:
            # the safety loop (hedges, STOP) is stuck: place nothing; after 60 s stop for a restart (audit-2 N6)
            if lag > 60.0 and not self._stop_req:
                self.fatal = f"safety loop silent {lag:.0f} s"
                log.critical("FATAL: %s: stopping so the supervisor restarts the bot", self.fatal)
                self.request_stop()
                return True
            if now - self._stall_logged >= 10.0:
                self._stall_logged = now
                log.error("safety loop silent %.0f s: no new orders until it is back", lag)
            return False
        ok = await self._stage("observe", self._observe, now)
        ok &= await self._stage("day", self._day, now)
        ok &= await self._stage("guards", self._guards, now)
        ok &= await self._stage("budget", self._budget, now)
        ok &= await self._stage("trade", self._trade, now)
        ok &= await self._stage("tuning", self._tune, now)
        ok &= await self._stage("accrue", self._accrue, now)
        if now - self._last_status >= 30:
            self._last_status = now
            log.info(self.status_line())
        eq = self.pair_equity()
        if eq is not None:
            if self.ledger.start_equity is None:
                self.ledger.start_equity = eq
            self.ledger.pnl_usd = eq - self.ledger.start_equity
        if now - self._last_ledger_write >= 300:
            self._last_ledger_write = now
            self.journal.write("ledger", **self.ledger.as_dict())
            self.save_state()                            # the epoch ledger survives restarts (N9)
        self._last_tick = now
        return not ok

    def _advance(self, now: float) -> None:
        for leg in (self.tx, self.hl):
            adv = getattr(leg.exchange, "advance", None)
            if adv is not None:
                adv(now)

    def _day(self, now: float) -> None:
        self._sync_halts()
        self.pair_risk.tick_day(self.pair_equity())
        self._sync_halts()
        if self.pair_risk.loss_halt and not self._was_loss_halted:
            # the day is over for this bot: after the flatten it stays flat until a human says `resume` (audit L4)
            self.exit_all = True
            self.save_state()
            log.error("pair loss halt: %s; positions %s, then flat until `resume`", self.pair_risk.loss_halt,
                      "flattened" if self.cfg["risk"].get("flatten_on_loss_halt", True) else "held")
        self._was_loss_halted = bool(self.pair_risk.loss_halt)

    def _guards(self, now: float) -> None:
        self._liq_guard(now)
        self._outage_guard(now)

    def _set_hold_only(self, reason: str, until: float) -> None:
        if self.hold_only and self.hold_only.get("reason") == reason:
            return
        self.hold_only = {"reason": reason, "until": until}
        log.error("HOLD-ONLY until %s UTC: %s (no entries or increases; exits and hedges continue)",
                  datetime.fromtimestamp(until, timezone.utc).strftime("%Y-%m-%d %H:%M"), reason)
        self.journal.write("hold_only", reason=reason, until=until)
        self.save_state()

    def _budget(self, now: float) -> None:
        """The weekly net-cost budget: fees + legging - funding this epoch above dn.budget.weekly_cost_usd puts the
        bot on hold-only until the next epoch (Monday 00:00 UTC). Expired holds clear themselves."""
        self._roll_epoch(now)                            # a new epoch starts a new budget before it is checked
        if self.hold_only and now >= float(self.hold_only.get("until", 0)):
            log.warning("hold-only over (%s)", self.hold_only.get("reason"))
            self.journal.write("hold_only_end", reason=self.hold_only.get("reason"))
            self.hold_only = None
            self.save_state()
        cap = float(self.d["budget"]["weekly_cost_usd"])
        cost = self.ledger.as_dict()["cost_usd"]
        if cap > 0 and cost > cap:
            self._set_hold_only(f"weekly net cost ${cost:.2f} > budget ${cap:.2f}", self.ledger.epoch + 7 * 86400)

    async def _trade(self, now: float) -> None:
        pr = self.pair_risk
        halted = pr.halted()
        self.flattening = (self.urgent_flatten or (pr.paused is not None and pr.flatten) or
                           (bool(pr.loss_halt) and bool(self.cfg["risk"].get("flatten_on_loss_halt", True))))
        if self.flattening:
            await self._flatten_step()
        elif self.liq_reduce:
            await self._cancel_work("liq-reduce")          # our own resting bid/ask would block the IOC (self-cross)
            for s, floor_units in list(self.liq_reduce.items()):
                u = abs(self.tx.exchange.pos_units(s))
                if u <= floor_units + self.tx.specs[s].step:
                    del self.liq_reduce[s]
                    self._liq_done[s] = now
                    log.warning("liquidation reduce of %s done", s)
                    continue
                await self._unwind(self.tx, s, u - floor_units)
        elif halted is not None:
            await self._cancel_work(f"halted: {halted[0]}")
        else:
            if now - self.last_plan >= self.d["plan_every_s"]:
                self._plan(now)
            for s in self.markets:
                await self._execute(s, now)

    async def _flatten_step(self) -> None:
        """Reduce-only IOCs on every reachable leg that holds a position. While flattening, hedges may only
        reduce (never re-open a leg being closed), so an outage flatten of the hedge leg is not undone (L6)."""
        await self._cancel_work("flatten")
        for s in self.markets:
            mk = self.maker_hedge(s)
            if mk is not None and mk.status != "cancelling":
                await self.send(self.hl, [Cancel(s, mk.cid)])   # flattening hedges with IOCs, not resting orders
            for leg in (self.tx, self.hl):
                u = leg.exchange.pos_units(s)
                if u and self.venue_up(leg) and not (leg is self.hl and self.hedge_busy(s)):
                    await self._unwind(leg, s, abs(u))

    def _tune(self, now: float) -> None:
        dt_h = max(0.0, min(now - self._last_tick, 60.0)) / 3600.0
        for s in self.markets:
            self.tuner.observe_held(s, abs(self.tx.exchange.pos_units(s)) * (self.tx.mid(s) or 0.0), dt_h)
        for name in self.tuner.step():
            self.journal.write("tuned", knob=name)

    async def _stuck_cancels(self, now: float) -> None:
        """Re-send cancels for TxFlow orders whose cancel did not land (audit H1). The adapter decides which
        (stuck_cancels), and they come back already approved by the gate."""
        fn = getattr(self.tx.exchange, "stuck_cancels", None)
        if fn is None:
            return
        ops = fn(now)
        if ops:
            log.warning("re-sending %d stuck TxFlow cancel(s)", len(ops))
            await self.tx.exchange.submit(ops)

    # ------------------------------------------------------------------ halts
    def _sync_halts(self) -> None:
        pr = self.pair_risk
        for leg in (self.tx, self.hl):
            leg.risk.paused = pr.paused
            leg.risk.flatten = pr.flatten
            leg.risk.loss_halt = pr.loss_halt
            leg.risk.exchange_halt = getattr(leg.exchange, "fatal", None)

    def resume(self) -> str:
        """Console `resume`: clears pause, flatten, exit, outage flatten, and both legs' rate halts (L5)."""
        self.exit_all = False
        self.urgent_flatten = False
        for leg in (self.tx, self.hl):
            leg.risk.rate_halt = None
            leg.breaches.clear()
        msg = self.pair_risk.resume()
        self._sync_halts()
        self.save_state()
        return msg

    async def _on_stop(self) -> None:
        first = not self.stopped
        if first:
            self.stopped = True
            self._last_status = 0.0                      # say what stays open right away
            log.error("STOP file: cancelling every resting order on both venues; NOTHING is flattened")
        if any(o.status != "cancelling" for l in (self.tx, self.hl) for o in l.exchange.live_orders()):
            await self.cancel_all("STOP file")
        open_pos = {s: (self.tx.exchange.pos_units(s), self.hl.exchange.pos_units(s)) for s in self.markets
                    if self.tx.exchange.pos_units(s) or self.hl.exchange.pos_units(s)}
        now = self.clock()
        if now - self._last_status >= 30:
            self._last_status = now
            if open_pos:
                naked = {s: round(self.naked_usd(s), 2) for s in open_pos
                         if self.naked_usd(s) > self.d["legging"]["tolerance_usd"]}
                log.error("STOP: positions stay open (txflow, hedge units): %s%s", open_pos,
                          f"; NAKED delta USD {naked}" if naked else "")
                self.journal.write("stop_open_positions", positions=open_pos, naked=naked)
            else:
                log.warning("STOP: no position, no resting order; waiting")

    # ------------------------------------------------------------------ data
    def _update_health(self, now: float) -> None:
        """A venue is down when its feed is disconnected or silent, a book is missing, or (testnet/live) the
        adapter reports its account data stale. A quiet market (no book change) is not an outage: its own
        book age only blocks that market (book_problems)."""
        o = self.d["outage"]
        for leg in (self.tx, self.hl):
            f = leg.feed
            stale = (not getattr(f, "connected", True) or now - getattr(f, "last_msg", now) > o["feed_silent_s"]
                     or any(not leg.book(s).ready for s in self.markets))
            healthy = leg.exchange.healthy() if not leg.paper else True
            up = not stale and healthy
            if up and leg.down_since is not None:
                log.warning("%s is back after %.0f s", leg.name, now - leg.down_since)
                self.journal.write("venue_up", leg=leg.name, down_s=round(now - leg.down_since, 1))
                leg.down_since = None
                self._restored_down.pop(leg.name, None)
                self.save_state()
            elif not up and leg.down_since is None:
                # a restart during an outage keeps the outage's start, so its flatten timer does not restart (N14)
                leg.down_since = min(now, self._restored_down.pop(leg.name, now))
                log.warning("%s down (stale book or account data): no new orders there", leg.name)
                self.journal.write("venue_down", leg=leg.name)
                self.save_state()
            elif up:
                self._restored_down.pop(leg.name, None)

    def _observe(self, now: float) -> None:
        for s in self.markets:
            a, b = self.tx.mid(s), self.hl.mid(s)
            if a and b and self.venue_up(self.tx) and self.venue_up(self.hl):
                self.basis.observe(s, a, b)

    def _accrue(self, now: float) -> None:
        dt = max(0.0, min(now - self._last_tick, 60.0))
        self._roll_epoch(now)
        L = self.ledger
        h = dt / 3600.0
        oi = sum(abs(self.tx.exchange.pos_units(s)) * (self.tx.mid(s) or 0.0) for s in self.markets)
        L.oi_usd_h += oi * h
        L.tvl_usd_h += (self.tx.equity() or 0.0) * h
        L.hours += h
        if oi > 0:
            L.hours_in_market += h
        hour = int(now // 3600)
        if self._funding_hour is None:
            self._funding_hour = hour
        elif hour > self._funding_hour:
            self._funding_hour = hour
            self._book_funding()

    def _book_funding(self) -> None:
        """One hourly funding payment per leg at the latest polled rate (+ = longs pay). Paper: it moves the
        simulated equity. Testnet/live: the venue moves the real equity; the ledger keeps this as an estimate."""
        for leg, venue in ((self.tx, TX), (self.hl, HEDGE)):
            for s in self.markets:
                u, r, mid = leg.exchange.pos_units(s), self.fb.get(venue, s), leg.mid(s)
                if not u or r is None or not mid:
                    continue
                pay = -u * mid * r / 100.0
                if leg.paper:
                    leg.funding_paid += pay
                if leg is self.tx:
                    self.ledger.funding_tx += pay
                else:
                    self.ledger.funding_hl += pay
                self.journal.write("funding", leg=leg.name, sym=s, units=u, rate_pct_h=r, usd=round(pay, 6),
                                   estimate=not leg.paper)

    def _roll_epoch(self, now: float) -> None:
        e = epoch_start(now)
        if e != self.ledger.epoch:
            self.journal.write("epoch", **self.ledger.as_dict())
            self.ledgers.append(self.ledger.as_dict())
            self.ledger = Ledger(epoch=e)

    # ------------------------------------------------------------------ planning
    def total_target_usd(self) -> float:
        """dn.notional_usd, capped at 95% of the leverage cap on EACH leg's own equity: the TxFlow leg holds only
        the margin it needs, so it binds first."""
        cap = self.d["notional_usd"]
        lev = self.cfg["risk"]["leverage_cap"]
        for leg in (self.tx, self.hl):
            eq = leg.equity()
            if eq is not None and eq > 0:
                cap = min(cap, eq * lev * 0.95)
        return max(cap, 0.0)

    def _plan(self, now: float) -> None:
        self.last_plan = now
        mids = {s: self.tx.mid(s) for s in self.markets if self.tx.mid(s)}
        if any(self.fb.carry(s) is None for s in self.markets):
            return
        adj = self.tuner.cost_adjustments(self.markets) if self.tuner.enabled else None
        new, reasons, rebalanced = self.planner.plan(self.plans, self.fb, self.total_target_usd(), now,
                                                     self.last_rebalance, mids, cost_adj=adj,
                                                     hold_only=bool(self.hold_only))
        changed = any(new[s].changed_at != self.plans[s].changed_at for s in self.markets)
        self.plans = new
        if rebalanced:
            self.last_rebalance = now
        if changed or rebalanced:
            self.save_state()
            log.info("plan: %s", "; ".join(reasons))
            self.journal.write("plan", reasons=reasons, carry={s: self.fb.carry(s) for s in self.markets},
                               cost_adj=adj, plans={s: p.__dict__ for s, p in self.plans.items()})

    def goal_units(self, sym: str) -> float:
        """Signed TxFlow units this market should be at now (closes first when the direction flips)."""
        if self.exit_all or sym in self.disabled:
            return 0.0
        p = self.plans[sym]
        cur = self.tx.exchange.pos_units(sym)
        if cur and sgn(p.units) != sgn(cur):
            return 0.0
        return p.units

    # ------------------------------------------------------------------ execution (TxFlow maker orders)
    async def _cancel_work(self, why: str) -> None:
        for s in self.markets:
            cid = self.work[s]
            if cid is not None:
                o = self.tx.exchange.order(cid)
                if o is not None and o.status != "cancelling":
                    await self.send(self.tx, [Cancel(s, cid)])
                    self.journal.write("cancel", sym=s, cid=cid, why=why)
                if o is None:
                    self.work[s] = None

    def _touch_price(self, sym: str, buy: bool) -> float | None:
        """entry.offset_ticks: -1 = one tick inside the spread (when there is room), 0 = join the touch,
        k > 0 = k ticks behind it (tuned within its bounds by loop 1)."""
        bk = self.tx.book(sym)
        sp = self.tx.specs[sym]
        bb, ba = bk.best_bid, bk.best_ask
        if bb is None or ba is None:
            return None
        k = int(self.d["entry"]["offset_ticks"])
        gap_ticks = round((ba - bb) / sp.tick)
        if k < 0 and gap_ticks < 2:
            k = 0
        return sp.px_f(sp.px_i(bb) - k) if buy else sp.px_f(sp.px_i(ba) + k)

    async def _execute(self, sym: str, now: float) -> None:
        sp = self.tx.specs[sym]
        mid = self.tx.mid(sym)
        cid = self.work[sym]
        o = self.tx.exchange.order(cid) if cid is not None else None
        if cid is not None and o is None:
            self.work[sym] = None
        if mid is None:
            return
        cur = self.tx.exchange.pos_units(sym)
        diff = self.goal_units(sym) - cur
        min_usd = max(self.d["hedge"]["min_usd"], sp.min_quote)
        if abs(diff) * mid < min_usd:
            if o is not None and o.status != "cancelling":
                await self.send(self.tx, [Cancel(sym, o.cid)])
            return
        buy = diff > 0
        reduce = cur != 0 and sgn(diff) != sgn(cur)
        size = min(abs(diff), self.d["entry"]["slice_usd"] / mid)
        if reduce:
            size = min(size, abs(cur))
        size = sp.floor_sz(size)
        if size <= 0 or size * mid < min_usd:
            return
        blockers = self.exit_blockers(sym) if reduce else self.entry_blockers(sym, size if buy else -size)
        if reduce and not blockers:                          # voluntary exits also wait for a sane basis
            dev = self.basis.dev(sym)
            if self.basis.warm(sym) and dev is not None and abs(dev) > self.d["entry"]["basis_band_bps"]:
                blockers = ["basis-off"]
        if blockers:
            hard = [b for b in blockers if b in HARD_BLOCKERS]
            if hard and o is not None and o.status != "cancelling":
                await self.send(self.tx, [Cancel(sym, o.cid)])
                self.journal.write("cancel", sym=sym, cid=o.cid, why=hard[0])
            return
        px = self._touch_price(sym, buy)
        if px is None:
            return
        if o is not None:
            if o.status == "cancelling":
                return
            if o.is_ask == buy or o.reduce_only != reduce:
                await self.send(self.tx, [Cancel(sym, o.cid)])
                return
            moved = abs(px - o.price) / sp.tick >= self.d["entry"]["reprice_ticks"]
            too_big = o.size > size + sp.step / 2
            if (moved or too_big) and now - o.modified >= self.d["entry"]["min_rest_s"]:
                await self.send(self.tx, [Modify(sym, o.cid, px, min(o.size, size), is_ask=o.is_ask)])
            return
        cid = self.next_cid()
        res = await self.send(self.tx, [Place(sym, not buy, px, size, cid, tif="post_only", reduce_only=reduce,
                                              tag="exit" if reduce else "entry")])
        if res[0] is not None and res[0].ok:
            self.work[sym] = cid
            self.placed[cid] = (now, self.d["entry"]["offset_ticks"])
            if len(self.placed) > 5000:
                for old in sorted(self.placed)[:2500]:
                    del self.placed[old]

    # ------------------------------------------------------------------ hedging (Hyperliquid IOC)
    def _should_take(self, sym: str, net: float, now: float) -> str | None:
        """Why the hedge must cross the spread now, or None to keep it as a maker order."""
        if self.d["hedge"]["mode"] != "maker_first":
            return "mode taker"
        if self.flattening or self.urgent_flatten:
            return "flattening"
        since = self.naked_since.get(sym)
        if since is None:
            return None
        if now - since >= self.d["hedge"]["maker_wait_s"]:
            return f"maker hedge unfilled {now - since:.0f} s"
        mid = self.tx.mid(sym)
        ref = self.naked_ref.get(sym)
        if mid and ref:
            adverse = (ref - mid) / ref * 1e4 if net > 0 else (mid - ref) / ref * 1e4
            if adverse >= self.d["hedge"]["maker_max_adverse_bps"]:
                return f"price ran {adverse:.1f} bps"
        return None

    async def _hedge(self, sym: str, now: float) -> None:
        if self.hedge_busy(sym) or not self.venue_up(self.hl):
            return
        if self.unwind_live(self.hl, sym) or self.unwind_live(self.tx, sym):
            return                                       # an unwind on either leg is in flight: wait for it (N2)
        if now - self.hedge_at[sym] < self.d["hedge"]["retry_s"] and self.hedge_cid[sym] is not None:
            return
        sp = self.hl.specs[sym]
        bk = self.hl.book(sym)
        mid = bk.mid
        if mid is None or bk.best_bid is None or bk.best_ask is None:
            return
        tx_u, hl_u = self.tx.exchange.pos_units(sym), self.hl.exchange.pos_units(sym)
        net = tx_u + hl_u
        sell = net > 0
        mk = self.maker_hedge(sym)
        # one slice at most (max_order_usd), never more than the net (audit L1)
        size = sp.floor_sz(min(abs(net), self.cfg["risk"]["max_order_usd"] * 0.98 / mid))
        if size <= 0 or size * mid < self.d["hedge"]["min_usd"]:
            if mk is not None and mk.status != "cancelling":
                await self.send(self.hl, [Cancel(sym, mk.cid)])       # nothing left to hedge
            return
        reduce = hl_u != 0 and sgn(hl_u) == (1 if sell else -1) and size <= abs(hl_u) + 1e-12
        if self.flattening and not reduce:
            return                                       # while flattening, never re-open a leg being closed
        take = self._should_take(sym, net, now)
        if mk is not None:
            # a resting maker hedge: keep it while it matches; otherwise cancel (re-placed next tick)
            if mk.status == "cancelling":
                return
            target = bk.best_ask if sell else bk.best_bid
            wrong = (mk.is_ask != sell or abs(mk.size - size) > sp.step / 2
                     or (abs(mk.price - target) >= sp.tick * self.d["hedge"]["maker_reprice_ticks"]
                         and now - mk.modified >= self.d["hedge"]["maker_min_rest_s"]))
            if take or wrong:
                await self.send(self.hl, [Cancel(sym, mk.cid)])
            return
        from ..hyperliquid import round_px                     # Hyperliquid's 5-significant-figure price rule
        cid = self.next_cid()
        if take:
            if take not in ("mode taker", "flattening"):
                day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
                if self.taker_day[0] != day:
                    self.taker_day = [day, 0.0]
                self.taker_day[1] += size * mid
                cap = float(self.d["hedge"]["taker_cap_usd_day"])
                if cap > 0 and self.taker_day[1] > cap:
                    tomorrow = (int(now // 86400) + 1) * 86400.0
                    self._set_hold_only(f"taker hedges ${self.taker_day[1]:.0f} today > cap ${cap:.0f}", tomorrow)
            touch = bk.best_bid if sell else bk.best_ask
            slip = self.d["hedge"]["slip_bps"] / 1e4
            px = round_px(touch * (1 - slip) if sell else touch * (1 + slip), sp.size_dec, up=not sell)
            op = Place(sym, sell, px, size, cid, tif="ioc", reduce_only=reduce, tag="hedge")
            self.hedge_cid[sym], self.hedge_at[sym] = cid, now
        else:
            touch = bk.best_ask if sell else bk.best_bid              # join the passive side: a maker hedge
            px = touch
            op = Place(sym, sell, px, size, cid, tif="post_only", reduce_only=reduce, tag="hedge")
        self.hedge_touch[cid] = bk.best_bid if sell else bk.best_ask
        res = await self.send(self.hl, [op])
        if op.tif == "ioc":
            if res[0] is None or not res[0].ok:
                self.hedge_cid[sym] = None if res[0] is None else cid
        elif res[0] is not None and res[0].ok:
            self.mhedge[sym] = cid
        if len(self.hedge_touch) > 2000:
            for old in sorted(self.hedge_touch)[:1000]:
                del self.hedge_touch[old]
        self.journal.write("hedge", sym=sym, net=net, side="sell" if sell else "buy", sz=size, px=px, tif=op.tif,
                           why=take, reduce_only=reduce, ok=None if res[0] is None else res[0].ok,
                           detail=None if res[0] is None else res[0].detail)

    async def _legging_guard(self, sym: str, now: float) -> None:
        lg = self.d["legging"]
        net_units = self.tx.exchange.pos_units(sym) + self.hl.exchange.pos_units(sym)
        mid = self.tx.mid(sym)                      # TxFlow terms: the unhedged fills' prices are TxFlow prices
        if mid is None and self.hl.mid(sym):
            mid = self.hl.mid(sym) * (1 + self.basis.ema.get(sym, 0.0) / 1e4)
        if mid is None:
            return
        if abs(net_units) * mid <= lg["tolerance_usd"]:
            if self.naked_since[sym] is not None:
                self.journal.write("hedged", sym=sym, after_s=round(now - self.naked_since[sym], 2))
            self.naked_since[sym] = None
            self.naked_ref[sym] = None
            return
        if self.naked_since[sym] is None:
            self.naked_since[sym] = now
            self.naked_ref[sym] = self.unhedged_vwap(sym, sgn(net_units)) or mid
            return
        age = now - self.naked_since[sym]
        ref = self.naked_ref[sym] or mid
        adverse = (ref - mid) / ref * 1e4 if net_units > 0 else (mid - ref) / ref * 1e4
        if age < lg["max_s"] and adverse < lg["max_gap_bps"]:
            return
        if self.hedge_busy(sym) and age < self.d["hedge"]["stale_s"] and adverse < lg["max_gap_bps"]:
            return    # a hedge in flight decides, unless it is overdue or the price ran away (audit L3, audit-2 N1)
        # naked too long or too far: cut the excess where it sits (reduce-only IOC), then cool down
        first = now >= self.cooldown_until
        if first:
            self.ledger.forced_flattens += 1
            log.error("LEGGING: %s naked %+.6f units ($%.0f) for %.1f s, %.1f bps adverse: flattening the excess",
                      sym, net_units, abs(net_units) * mid, age, adverse)
            self.journal.write("leg_flatten", sym=sym, net_units=net_units, age_s=round(age, 2),
                               adverse_bps=round(adverse, 2))
        self.cooldown_until = now + lg["cooldown_s"]
        if first:
            self.save_state()                        # a restart inside the cooldown must not re-enter (N14)
        await self._cancel_work("legging")
        mk = self.maker_hedge(sym)
        if mk is not None:                           # a resting hedge could still fill: cancel it, act next tick
            if mk.status != "cancelling":
                await self.send(self.hl, [Cancel(sym, mk.cid)])
            return
        tx_u, hl_u = self.tx.exchange.pos_units(sym), self.hl.exchange.pos_units(sym)
        net_units = tx_u + hl_u                      # re-read after the await (audit L3)
        if abs(net_units) * mid <= lg["tolerance_usd"]:
            return
        if sgn(tx_u) == sgn(net_units) and self.venue_up(self.tx):
            await self._unwind(self.tx, sym, min(abs(net_units), abs(tx_u)))
        elif sgn(hl_u) == sgn(net_units) and self.venue_up(self.hl):
            await self._unwind(self.hl, sym, min(abs(net_units), abs(hl_u)))

    async def _unwind(self, leg: Leg, sym: str, units: float) -> None:
        """Reduce-only IOC on one leg, at most one slice, never more than the position, priced from the MID so a
        wide spread cannot get it vetoed by the unwind-slippage cap (audit L2). If our own resting order blocks
        it (self-cross), that market's orders are cancelled outright, whatever their status (audit H1)."""
        if units <= 0 or not self.venue_up(leg) or self.unwind_live(leg, sym):
            return
        key = (leg.name, sym)
        sp = leg.specs[sym]
        bk = leg.book(sym)
        pos = leg.exchange.pos_units(sym)
        mid = bk.mid
        if not pos or not mid:
            return
        sell = pos > 0
        slip = (self.cfg["risk"]["unwind"]["max_slippage_bps"] - 1.0) / 1e4
        raw = mid * (1 - slip) if sell else mid * (1 + slip)
        if leg is self.hl:
            from ..hyperliquid import round_px
            px = round_px(raw, sp.size_dec, up=sell)     # rounded TOWARD the mid: stays inside the cap
        else:
            px = sp.ceil_px(raw) if sell else sp.floor_px(raw)
        # sized at the LIMIT price, with a margin: the gate checks price x size there (audit-3 HIGH-1)
        size = sp.floor_sz(min(units, abs(pos), self.cfg["risk"]["max_order_usd"] * 0.98 / px))
        if size <= 0:
            return
        cid = self.next_cid()
        self._unwind_busy.add(key)                       # reserved across the await: one unwind at a time (N3)
        try:
            res = await self.send(leg, [Place(sym, sell, px, size, cid, tif="ioc", reduce_only=True, tag="unwind")])
        finally:
            self._unwind_busy.discard(key)
        if res[0] is not None and res[0].ok:
            self.unwind_cid[key] = cid
            self.unwind_at[key] = self.clock()
        elif res[0] is None and leg.risk.last_veto == "self-cross":
            log.warning("unwind of %s on %s blocked by our own order: cancelling that market's orders", sym, leg.name)
            await self.send(leg, [CancelAll(sym)])       # `work` stays: _execute sees the order go (N3)

    # ------------------------------------------------------------------ guards
    def _liq_guard(self, now: float) -> None:
        lq = self.d["liq"]
        for leg in (self.tx, self.hl):
            for s in self.markets:
                ld = leg.exchange.liq_distance_pct(s)
                if ld is None or not leg.exchange.pos_units(s):
                    continue
                key = (leg.name, s)
                if ld < lq["warn_pct"] and now - self._liq_warned.get(key, 0.0) > 600:
                    self._liq_warned[key] = now
                    log.warning("LIQUIDATION DISTANCE %s %s %.1f%% (< %.0f%%): move collateral to that venue",
                                leg.name, s, ld, lq["warn_pct"])
                    self.journal.write("liq_warn", leg=leg.name, sym=s, distance_pct=round(ld, 2))
                if (ld < lq["reduce_pct"] and s not in self.liq_reduce
                        and now - self._liq_done.get(s, -1e18) > 60.0):     # let the venue re-price margin first
                    u = self.tx.exchange.pos_units(s)
                    target = abs(u) * 0.5
                    self.liq_reduce[s] = target
                    p = self.plans[s]                       # the plan shrinks too, or execution would rebuild it
                    mid = self.tx.mid(s) or 0.0
                    self.plans[s] = MarketPlan(p.dir, target * mid, sgn(u) * target, now)
                    self.save_state()
                    log.error("LIQUIDATION DISTANCE %s %s %.1f%% (< %.0f%%): halving %s on both legs",
                              leg.name, s, ld, lq["reduce_pct"], s)
                    self.journal.write("liq_reduce", leg=leg.name, sym=s, distance_pct=round(ld, 2),
                                       to_units=target)

    def _outage_guard(self, now: float) -> None:
        lim = self.d["outage"]["flatten_after_min"] * 60.0
        if lim <= 0 or self.urgent_flatten:
            return
        for down, up in ((self.tx, self.hl), (self.hl, self.tx)):
            if down.down_since is not None and up.down_since is None and now - down.down_since >= lim:
                self.urgent_flatten = True
                self.pair_risk.paused = (f"{down.name} unreachable {lim / 60:.0f} min: the {up.name} leg is being "
                                         f"flattened; check both venues, then `resume`")
                self.save_state()
                log.critical("OUTAGE: %s down for %.0f min; flattening the %s leg. When %s returns its leg is "
                             "naked: the hedger closes it (reduce-only) while the bot stays paused", down.name,
                             (now - down.down_since) / 60, up.name, down.name)
                self.journal.write("outage_flatten", down=down.name, flatten=up.name)

    # ------------------------------------------------------------------ console helpers
    def status_line(self) -> str:
        h = self.pair_risk.halted()
        parts = [f"dn-{self.mode}"]
        for s in self.markets:
            t, g = self.tx.exchange.pos_units(s), self.hl.exchange.pos_units(s)
            c = self.fb.carry(s)
            b = self.basis.last.get(s)
            p = self.plans[s]
            parts.append(f"{s} tx {t:+.4f} hl {g:+.4f} naked ${self.naked_usd(s):.0f} tgt "
                         f"{'L' if p.dir > 0 else 'S' if p.dir < 0 else '-'}${p.usd:.0f} "
                         f"carry {'' if c is None else f'{c:+.5f}'}%/h basis "
                         f"{'' if b is None else f'{b:+.1f}'}")
        eq_t, eq_h = self.tx.equity(), self.hl.equity()
        day = self.pair_risk.day_pnl(self.pair_equity())
        L = self.ledger
        parts.append(f"eq tx {eq_t if eq_t is None else round(eq_t, 2)} hl {eq_h if eq_h is None else round(eq_h, 2)} "
                     f"day {day if day is None else round(day, 2)}")
        parts.append(f"epoch pnl ${L.pnl_usd:+.2f} funding ${L.funding_tx + L.funding_hl:+.2f} fees "
                     f"${L.tx_fees + L.hl_fees:.2f} legging ${L.legging_cost:.2f} edge ${L.maker_edge_usd:+.2f} vol "
                     f"${L.tx_volume:,.0f} avgOI ${L.oi_usd_h / L.hours if L.hours else 0:,.0f} taker-hedge "
                     f"${L.taker_hedge_usd:,.0f}")
        if self.hold_only:
            parts.append(f"HOLD-ONLY ({self.hold_only.get('reason')})")
        parts.append(f"halt {h[0] if h else 'no'}{' STOP' if self.stopped else ''}"
                     f"{' EXIT' if self.exit_all else ''}{' FLATTEN' if self.urgent_flatten else ''}"
                     f"{' down:' + ','.join(l.name for l in (self.tx, self.hl) if l.down_since) if (self.tx.down_since or self.hl.down_since) else ''}")
        return " | ".join(parts)

    def pos_text(self) -> str:
        rows = ["market   txflow units   hedge units   net units   naked $   tx liq%   hl liq%"]
        for s in self.markets:
            t, g = self.tx.exchange.pos_units(s), self.hl.exchange.pos_units(s)
            lt, lh = self.tx.exchange.liq_distance_pct(s), self.hl.exchange.liq_distance_pct(s)
            rows.append(f"{s:<6} {t:>14.5f} {g:>13.5f} {t + g:>11.5f} {self.naked_usd(s):>9.2f} "
                        f"{'-' if lt is None else f'{lt:.1f}':>9} {'-' if lh is None else f'{lh:.1f}':>9}")
        return "\n".join(rows)

    def orders_text(self) -> str:
        rows = []
        for leg in (self.tx, self.hl):
            for o in leg.exchange.live_orders():
                rows.append(f"  {leg.name:<7} {o.symbol:<4} {'sell' if o.is_ask else 'buy ':<4} {o.size:>10.5f} @ "
                            f"{o.price:<12} {o.tif:<9} {o.tag:<7} {o.status:<10} cid {o.cid}")
        return "resting/in-flight orders:\n" + ("\n".join(rows) if rows else "  (none)")

    def plan_text(self) -> str:
        rows = [f"turnover {self.d['turnover']} {turnover(self.cfg)}; alloc {self.d['alloc']['mode']}; "
                f"total target ${self.total_target_usd():,.0f}/leg"]
        for s in self.markets:
            p = self.plans[s]
            c, tf, hf = self.fb.carry(s), self.fb.get(TX, s), self.fb.get(HEDGE, s)
            age_h = (self.clock() - p.changed_at) / 3600 if p.changed_at else None
            net = None if c is None else self.planner.net_rate(abs(c))
            rows.append(f"  {s}: net carry after a round trip {'-' if net is None else f'{net:+.5f}'}%/h; "
                        f"exit below {self.planner.exit_threshold():+.5f}%/h")
            rows.append(f"  {s}: {'long' if p.dir > 0 else 'short' if p.dir < 0 else 'none'} TxFlow ${p.usd:,.0f} "
                        f"({p.units:+.5f} u), held {'-' if age_h is None else f'{age_h:.1f} h'}; funding %/h tx "
                        f"{tf} hl {hf} carry ema {c}; basis {self.basis.last.get(s)} ema {self.basis.ema.get(s)}")
        return "\n".join(rows)
