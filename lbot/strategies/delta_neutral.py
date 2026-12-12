"""Delta-neutral TxFlow points strategy: real TxFlow perp positions, hedged 1:1 on a second venue (Lighter on
Robinhood Chain by default, Hyperliquid as a fallback). Both legs earn their venue's points.

What it does (docs/delta-neutral.md has the why and the numbers). Objective: stay profitable, or lose as little
as possible; points come from holding open interest, plus a genuine-activity floor when one is configured.
  * CARRY FIRST: a market is held only while the funding carry (hedge funding - TxFlow funding, in the held
    direction) pays for a maker round trip over the expected holding time; it is left only when holding costs
    more than leaving. Nothing pays: nothing is held;
  * MAKER-ONLY volume: TxFlow entries and exits are post-only; each TxFlow fill is hedged by a post-only order
    at the hedge venue's touch, escalated to an IOC only after hedge.maker_wait_s or a hedge.maker_max_adverse_bps
    move, within a daily taker cap;
  * DOWNSIDE CAPS: weekly net-cost budget (breach -> hold-only), pair daily loss stop, per-leg leverage
    (dn.leverage, up to each venue's max), AUTO-DELEVERAGE of both legs before either nears liquidation,
    a collateral-imbalance alert (transfers stay manual), legging cap;
  * every order is journalled with its reason (carry, rebalance, deleverage, activity floor, risk).

Who decides what: this script places, hedges, cancels and checks every order, deterministically. LLM agents
only read its status and journal (tools/dn_status.py) and propose config diffs; Jenson approves them.

Safety, in order of precedence (each is enforced in code, see tests/test_dn_*.py):
  STOP file      cancel every resting order on both venues, send nothing else, and say loudly what stays open
  pair loss      combined equity of both legs fell risk.daily_loss_usd since 00:00 UTC: cancel, flatten pairwise
  legging        a naked leg above legging.tolerance_usd for legging.max_s (or a legging.max_gap_bps move):
                 flatten the excess with a reduce-only IOC, then no entries for legging.cooldown_s
  deleverage     either leg's liquidation distance under T = move_k x the realised 1 h move: trim BOTH legs of
                 every held market by one factor (maker first; IOCs if it keeps shrinking); entries stop where the
                 projected distance would fall under T x entry_headroom
  outage         a venue's book or account data stale: no new orders there (no TxFlow orders at all while the
                 hedge venue is down); one venue down outage.flatten_after_min: flatten the reachable leg, pause
  gate           every order passes LegRisk.approve (core caps per leg + pair rules); adapters accept nothing else
  budget         Lighter's 60 requests/min: non-urgent sends leave dn.hedge_limits.reserve for hedges and cancels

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
from ..risk import RiskManager, atomic_write
from . import dn_gap
from .dn_config import (boost_auto, hedge_fees, leg_risk_params, leverage, pair_notional, paper_run_key, same_book,
                        settled_feed, turnover)
from .dn_risk import LegRisk
from .dn_tuning import Sample, Tuner

log = logging.getLogger("lbot.dn")
TX, HEDGE = "txflow", "hedge"
# Entry blockers that also cancel a resting TxFlow order. The others (a fill being hedged, the basis drifting
# out of its band) only stop NEW orders and modifies: cancelling on every partial fill would churn.
HARD_BLOCKERS = {"txflow-down", "hedge-down", "legging-cooldown", "exiting", "hold-only", "funding-stale",
                 "hedge-no-book", "reduce-only",
                 "hedge-book", "hedge-spread", "hedge-leverage", "liq-headroom", "delever", "event-leverage",
                 "volguard", "journal-down", "held-no-mark"}
# The hedge gate's vetoes that waiting does not cure: the hedge LEG has no room for this hedge (its inventory cap,
# its leverage, its liquidation distance). The excess on the other leg is then cut at once, not after
# legging.max_s.
HEDGE_CANNOT = ("hedge-max-inventory", "hedge:leverage", "hedge:liq-distance", "hedge:no-equity")
SETTLED_KEEP_H = 24 * 45        # settled funding kept per market and exchange (the longest window is 720 h)
FUNDING_BACK_H = 240            # hours a paper bot was not running that are still booked afterwards


def now_busy(ctl, sym: str) -> bool:
    """A primary-leg IOC of ours is still on the adapter's books (taker mode sends one at a time); one older than
    hedge.stale_s is the adapter's problem, not a reason to stop forever (audit 9, N8)."""
    old = ctl.clock() - float(ctl.d["hedge"]["stale_s"])
    return any(o.tif == "ioc" and o.tag in ("entry", "exit") and o.created >= old
               for o in ctl.tx.exchange.live_orders(sym))


def sgn(x: float) -> int:
    return 1 if x > 0 else (-1 if x < 0 else 0)


def due(now: float, last: float, every: float) -> bool:
    """`every` seconds have passed since `last` on the wall clock, or the clock stepped back past `last`. 13 Dec audit,
    disk-4/disk-5: a cadence or a retry timed by a wall-clock difference stood still for as long as a backward step
    (time sync, a fixed RTC): hedging of a market blocked, no paper save, for up to the step. Negative counts as due."""
    d = now - last
    return d < 0 or d >= every


# ------------------------------------------------------------------------------------------------ data

class FundingBook:
    """Latest funding per venue and market, in PERCENT PER HOUR (+ = longs pay), and the carry EMA.

    carry(sym) = hedge funding - TxFlow funding: what a long-TxFlow / short-hedge pair earns per hour, in %.
    The EMA is time-weighted (tau `carry.tau_h`) so poll spacing does not matter. An optional faster EMA
    (`carry.exit_tau_h`) times the level exit, which on the slow one lagged by days (audit 8, M4); `seed`
    starts both from the venues' settled hourly history instead of the first poll."""

    def __init__(self, tau_h: float, clock: Callable[[], float], fast_tau_h: float | None = None):
        self.tau = tau_h * 3600.0
        self.fast_tau = float(fast_tau_h) * 3600.0 if fast_tau_h else None
        self.clock = clock
        self.rate: dict[tuple[str, str], tuple[float, float]] = {}      # (venue, sym) -> (pct_h, at)
        self.ema: dict[str, float] = {}
        self._ema_t: dict[str, float] = {}
        self.fast: dict[str, float] = {}
        self.sign_since: dict[str, tuple[int, float]] = {}
        self.seeded: dict[str, int] = {}                 # sym -> hours of history the EMAs started from

    def _step(self, sym: str, c: float, now: float) -> None:
        if sym not in self.ema:
            self.ema[sym], self._ema_t[sym] = c, now
            self.fast[sym] = c
        else:
            dt = max(0.0, now - self._ema_t[sym])
            a = 1.0 - math.exp(-dt / self.tau) if self.tau > 0 else 1.0
            self.ema[sym] += a * (c - self.ema[sym])
            if self.fast_tau:
                f = 1.0 - math.exp(-dt / self.fast_tau)
                self.fast[sym] = self.fast.get(sym, c) + f * (c - self.fast.get(sym, c))
            self._ema_t[sym] = now
        s = sgn(self.ema[sym])
        if s and self.sign_since.get(sym, (0, 0.0))[0] != s:
            self.sign_since[sym] = (s, now)

    def update(self, venue: str, sym: str, pct_h: float, at: float | None = None) -> None:
        self.rate[(venue, sym)] = (pct_h, self.clock() if at is None else at)
        c = self.carry_now(sym)
        if c is not None:
            self._step(sym, c, self.clock())

    def seed(self, sym: str, rows: list[tuple[float, float]]) -> None:
        """Start the EMAs (and the sign clock) from settled hourly carry [(ts, %/h)], oldest first, so the slow
        EMA is a trailing mean from the first minute (one spiky first poll no longer sets it; audit 8, M4). Live
        polls continue from the last row. The venues' latest rates stay unset: funding-stale holds until a poll."""
        if sym in self.ema or not rows:
            return
        for t, c in rows:
            self._step(sym, float(c), float(t))
        self.seeded[sym] = len(rows)

    def carry_exit(self, sym: str) -> float | None:
        """The carry the level exit is timed on: the fast EMA when carry.exit_tau_h is set, else the slow one."""
        return self.fast.get(sym) if self.fast_tau else self.ema.get(sym)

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

    def dump(self) -> dict:
        return {"ema": self.ema, "ema_t": self._ema_t, "fast": self.fast,
                "sign_since": {s: list(v) for s, v in self.sign_since.items()}}

    def restore(self, d: dict, max_age_s: float = 2 * 3600) -> None:
        """A restart keeps the carry EMA and its sign clocks (audit-4 L9) when they are recent."""
        now = self.clock()
        for s, t in (d.get("ema_t") or {}).items():
            if now - float(t) < max_age_s and s in (d.get("ema") or {}):
                self.ema[s], self._ema_t[s] = float(d["ema"][s]), float(t)
                self.fast[s] = float((d.get("fast") or {}).get(s, self.ema[s]))
                if s in (d.get("sign_since") or {}):
                    sg, since = d["sign_since"][s]
                    self.sign_since[s] = (int(sg), float(since))


class BasisEMA:
    """TxFlow mid / hedge mid - 1, in bps, and its EMA. On 25 Oct both venues' prices sat a steady ~10-13 bps
    apart on all three markets (a quote-currency effect), so trading checks the basis against its own average,
    never against zero."""

    def __init__(self, tau_s: float, warm_s: float, clock: Callable[[], float]):
        self.tau, self.warm_s, self.clock = tau_s, warm_s, clock
        self.ema: dict[str, float] = {}
        self.var: dict[str, float] = {}                  # EMA variance of last - ema (basis timing)
        self.last: dict[str, float] = {}
        self._t: dict[str, float] = {}
        self._since: dict[str, float] = {}

    def observe(self, sym: str, tx_mid: float, hl_mid: float) -> None:
        b = (tx_mid / hl_mid - 1.0) * 1e4
        now = self.clock()
        self.last[sym] = b
        if sym not in self.ema:
            self.ema[sym], self._t[sym], self._since[sym], self.var[sym] = b, now, now, 0.0
            return
        dt = max(0.0, now - self._t[sym])
        a = 1.0 - math.exp(-dt / self.tau)
        d = b - self.ema[sym]
        self.ema[sym] += a * d
        self.var[sym] = (1 - a) * (self.var[sym] + a * d * d)
        self._t[sym] = now

    def warm(self, sym: str) -> bool:
        return sym in self._since and self.clock() - self._since[sym] >= self.warm_s

    def dev(self, sym: str) -> float | None:
        if sym not in self.ema:
            return None
        return self.last[sym] - self.ema[sym]

    def sd(self, sym: str) -> float | None:
        v = self.var.get(sym)
        return None if v is None else math.sqrt(max(v, 0.0))

    def dump(self) -> dict:
        """13 Dec audit 5, sim-2: per market what the average needs, for the state file (a restart started it again
        from the first price it saw, held every entry warm_s as basis-cold, then centred the band on that price)."""
        return {s: {"ema": self.ema[s], "var": self.var.get(s, 0.0), "last": self.last.get(s, self.ema[s]),
                    "t": self._t[s], "since": self._since[s]} for s in self.ema if s in self._t and s in self._since}

    def restore(self, d: dict) -> None:
        """Put dump() back for a market whose last observation is at most warm_s old at this clock; an older one (a
        long stop: the average would be stale, and a restart used to clear a basis-off stuck after a jump) or one
        from the future starts cold, as before. The warm-up resumes where the writer's last observation left it,
        so the restored average is never warmer than the process that wrote it. observe()'s dt-based weight takes
        in the gap. A value that cannot be read costs that market only."""
        now = self.clock()
        for s, v in d.items():
            try:
                ema, var, last, t, since = (float(v[k]) for k in ("ema", "var", "last", "t", "since"))
            except (KeyError, TypeError, ValueError):
                continue
            if not all(math.isfinite(x) for x in (ema, var, last, t, since)) or var < 0 or since > t:
                continue
            if not 0.0 <= now - t <= self.warm_s or s in self.ema:
                continue
            self.ema[s], self.var[s], self.last[s], self._t[s] = ema, var, last, t
            self._since[s] = now - (t - since)


class MoveTracker:
    """Realised 1 h move per market: (high - low) of the mid over the last 60 minutes, in % of the mid. Kept as
    one (low, high) per minute, so memory is fixed and a quiet feed changes nothing."""

    def __init__(self, clock: Callable[[], float]):
        self.clock = clock
        self.bars: dict[str, deque] = {}            # sym -> deque[(minute, lo, hi)]
        self.first: dict[str, float] = {}

    def observe(self, sym: str, mid: float) -> None:
        now = self.clock()
        m = int(now // 60)
        q = self.bars.setdefault(sym, deque(maxlen=90))
        self.first.setdefault(sym, now)
        if q and q[-1][0] == m:
            _, lo, hi = q[-1]
            q[-1] = (m, min(lo, mid), max(hi, mid))
        else:
            q.append((m, mid, mid))

    def warm_min(self, sym: str) -> float:
        return (self.clock() - self.first[sym]) / 60.0 if sym in self.first else 0.0

    def range_pct(self, sym: str) -> float | None:
        q = self.bars.get(sym)
        if not q:
            return None
        m0 = int(self.clock() // 60) - 59
        rows = [(lo, hi) for m, lo, hi in q if m >= m0]
        if not rows:
            return None
        lo, hi = min(r[0] for r in rows), max(r[1] for r in rows)
        return (hi - lo) / ((hi + lo) / 2) * 100.0 if hi > 0 else None

    def dump(self) -> dict:
        """13 Dec audit, risk-5: the minutes of the last hour, for the state file (a restart forgot the hour, and
        15 minutes later T read only the range seen since the restart)."""
        m0 = int(self.clock() // 60) - 59
        return {s: [list(b) for b in q if b[0] >= m0] for s, q in self.bars.items()}

    def restore(self, d: dict) -> None:
        """Put dump() back, keeping only the minutes still inside the last hour at this clock (an hours-old file sets
        nothing; a clock stepped back keeps no minute from the future). The restored minutes count toward the
        warm-up, as if they had been seen since the start."""
        now = self.clock()
        m1 = int(now // 60)
        for s, rows in d.items():
            q = deque(((int(m), float(lo), float(hi)) for m, lo, hi in rows if m1 - 59 <= int(m) <= m1), maxlen=90)
            if q and s not in self.bars:
                self.bars[s] = q
                self.first[s] = now - 60.0 * len(q)


class DepthEMA:
    """The thinner side of the hedge book within `within_bps` of the mid, USD, as an EMA (tau minutes)."""

    def __init__(self, within_bps: float, tau_min: float, clock: Callable[[], float]):
        self.within, self.tau, self.clock = within_bps, tau_min * 60.0, clock
        self.ema: dict[str, float] = {}
        self._t: dict[str, float] = {}

    def observe(self, sym: str, book) -> None:
        b, a = book.depth_usd(self.within)
        v = min(b, a)
        if v <= 0:
            return
        now = self.clock()
        if sym not in self.ema:
            self.ema[sym], self._t[sym] = v, now
            return
        k = 1.0 - math.exp(-max(0.0, now - self._t[sym]) / self.tau)
        self.ema[sym] += k * (v - self.ema[sym])
        self._t[sym] = now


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
              a held market is only resized UP into free room, never churned down while it still pays; a
              resize up is an entry for the extra notional, so it needs the entry bar too (paper 28 Oct)
      value   a held market counts at the dollars of its plan (the price the plan was written at), or, with
              alloc.mark_to_market, at the current price: then the cap binds on what the position is worth now.
              Without it the 3x pair of the 3-6 Dec paper run (BTC down 27% at its low) sat at 2.1-2.4x for over
              a quarter of the time with 2.85x allowed, and a rally lets a pair run above the cap until the
              deleverage rule steps in (tools/dn_size_backtest.py)
    """

    def __init__(self, cfg: dict):
        d = cfg["dn"]
        self.markets = list(cfg["markets"])
        self.alloc = d["alloc"]
        self.mark = bool(self.alloc.get("mark_to_market"))   # held markets count at the current price
        self.carry_p = d["carry"]
        self.turn = turnover(cfg)
        self.one_way_pct = one_way_cost_bps(cfg) / 100.0
        self.horizon_h = float(self.carry_p["horizon_h"])
        # FIXED-DIRECTION rule (dn.boost.directions non-empty; see dn_config): the direction of each market is
        # given (Lighter's weekly hedge-boost table), so the carry no longer picks it or has to pay a round trip
        b = d.get("boost") or {}
        self.boost_on = bool(b.get("directions"))
        self.boost: dict[str, int] = {s: int(v) for s, v in (b.get("directions") or {}).items()}
        self.boost_min = float(b.get("min_carry_pct_h") or 0.0)
        # The hourly rule (dn.boost.auto) turns a direction round by itself. sym -> when it was left for that: the
        # way back in is the other half of that one decision, so it does not wait for carry.reentry_cooldown_h
        # (the rule's own lead is what keeps it from turning back and forth)
        self.auto = boost_auto(cfg) is not None
        self.turned: dict[str, float] = {}

    def net_rate(self, carry_dir: float) -> float:
        """%/h left after amortising a full round trip (enter + exit, both legs) over the holding horizon."""
        return carry_dir - 2.0 * self.one_way_pct / self.horizon_h

    def exit_threshold(self) -> float:
        return -self.one_way_pct / float(self.carry_p["exit_horizon_h"])

    def boost_exit_level(self) -> float:
        """%/h. A held given direction is left once its carry has stayed below this: one exit's cost (per
        carry.exit_horizon_h) under the entry bar, or under zero when the bar is positive. Staying then costs more
        than leaving, and the gap between the two levels keeps a carry near the bar from churning the position."""
        return min(self.boost_min, 0.0) + self.exit_threshold()

    def _boost_level(self, sym: str, cur: MarketPlan, fb: FundingBook, now: float,
                     below_since: float | None, shortfall: float) -> tuple[int, str]:
        """A held given direction is left once holding has cost more than leaving for carry.flip_confirm_h."""
        fast = fb.carry_exit(sym)
        if below_since is not None and fast is not None and fast * cur.dir < self.boost_exit_level():
            budget = self.carry_p.get("exit_shortfall_pct")
            if now - below_since < self.carry_p["flip_confirm_h"] * 3600 and (budget is None
                                                                               or shortfall < float(budget)):
                return cur.dir, "below-unconfirmed"
            past_hold = now - cur.changed_at >= self.turn["min_hold_h"] * 3600
            return (0, "exit") if past_hold else (cur.dir, "exit-min-hold")
        return cur.dir, "hold"

    def _decide_boost(self, sym: str, cur: MarketPlan, fb: FundingBook, now: float,
                      below_since: float | None, shortfall: float, hold_only: bool = False,
                      flat: bool = False) -> tuple[int, str]:
        """The fixed-direction rule: enter the given direction when its carry is affordable, hold it, and leave
        only when the given direction changed or holding has cost more than leaving for carry.flip_confirm_h.
        flat: nothing is held on the primary behind the plan and no order of ours works there (see _plan)."""
        want = self.boost.get(sym, 0)
        c = fb.carry(sym)
        if cur.dir == 0:
            if not want:
                return 0, "not-boosted"
            if c is None:
                return 0, "no-carry"
            if c * want < self.boost_min:
                return 0, "carry-below-min"
            if cur.changed_at and now - cur.changed_at < self.carry_p.get("reentry_cooldown_h", 0.0) * 3600 \
                    and self.turned.get(sym) != cur.changed_at:
                return 0, "reentry-cooldown"
            return want, "enter"
        if want != cur.dir:                              # the direction turned round, or the market was dropped
            if want and hold_only and self.auto:
                # turned round while no entry is allowed (the cost budget is spent): leaving now would end the
                # position, and its points, with no way back in. It stays, in the direction that is not boosted,
                # unless holding it costs more than leaving
                d, why = self._boost_level(sym, cur, fb, now, below_since, shortfall)
                return d, "turn-waits-hold-only" if why == "hold" else why
            past_hold = now - cur.changed_at >= self.turn["min_hold_h"] * 3600
            # 13 Dec audit 5, gap-2: the min hold keeps a HELD position from churning. With nothing behind the plan (a
            # flatten or console exit kept it for `resume`) it re-opened the direction the rule had left, from flat,
            # for a round trip at the end of the hold: the turn is left at once (its way back in as any turn's)
            return (0, "exit") if past_hold or flat else (cur.dir, "exit-min-hold")
        return self._boost_level(sym, cur, fb, now, below_since, shortfall)

    def decide(self, sym: str, cur: MarketPlan, fb: FundingBook, now: float,
               below_since: float | None = None, shortfall: float = 0.0, hold_only: bool = False,
               flat: bool = False) -> tuple[int, str]:
        if self.boost_on:
            return self._decide_boost(sym, cur, fb, now, below_since, shortfall, hold_only, flat)
        c = fb.carry(sym)
        if c is None:
            return cur.dir, "no-carry"
        best = 1 if c >= 0 else -1
        s, since = fb.sign_since.get(sym, (0, now))
        if cur.dir == 0:
            if best not in self.carry_p.get("directions", [1, -1]):
                return 0, "direction-not-traded"
            if self.net_rate(abs(c)) - float(self.carry_p.get("entry_margin_pct_h") or 0.0) < 0:
                return 0, "carry-too-small"
            if cur.changed_at and now - cur.changed_at < self.carry_p.get("reentry_cooldown_h", 0.0) * 3600:
                return 0, "reentry-cooldown"
            if s != best or now - since < self.carry_p["entry_confirm_h"] * 3600:
                return 0, "entry-unconfirmed"
            return best, "enter"
        held = c * cur.dir
        below = self.carry_p.get("exit_below_pct_h")
        fast = fb.carry_exit(sym)
        if below is not None and below_since is not None and fast is not None and fast * cur.dir < float(below):
            # the premium collapsed: out once it has stayed below the level flip_confirm_h, or sooner once the
            # carry given up under the level (%·h) reaches exit_shortfall_pct (paying, not just earning less, gets
            # there sooner; audit 8, M4), past the min hold
            budget = self.carry_p.get("exit_shortfall_pct")
            if now - below_since < self.carry_p["flip_confirm_h"] * 3600 and (budget is None
                                                                               or shortfall < float(budget)):
                return cur.dir, "below-unconfirmed"
            if now - cur.changed_at < self.turn["min_hold_h"] * 3600:
                return cur.dir, "exit-min-hold"
            return 0, "exit"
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
        if self.boost_on:                                  # a fixed share each, held or not: the leg gates cap one
            w = {s: min(hi, 1.0 / len(self.markets)) for s in live}   # market at 1 / len(markets) of the notional
        elif self.alloc["mode"] == "equal":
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
             hold_only: bool = False, cap_usd: dict[str, float] | None = None,
             below_since: dict[str, float | None] | None = None,
             shortfall: dict[str, float] | None = None,
             trimmed_at: dict[str, float] | None = None,
             flat: dict[str, bool] | None = None) -> tuple[dict[str, MarketPlan], list[str], bool]:
        """Returns (new plans, reasons, rebalanced). Hold-only (budget or taker cap hit): exits only. cap_usd: most
        notional one market may get (the hedge book's depth cap). trimmed_at: each market's last deleverage trim;
        no resize up within min_hold_h of it. flat: the markets with nothing held behind their plan (gap-2)."""
        cap_usd = cap_usd or {}
        reasons: list[str] = []
        dirs, why = {}, {}
        for s in self.markets:
            dirs[s], why[s] = self.decide(s, plans[s], fb, now, (below_since or {}).get(s), (shortfall or {}).get(s, 0.0),
                                          hold_only=hold_only, flat=bool((flat or {}).get(s)))
            if hold_only and why[s] == "enter":
                dirs[s], why[s] = 0, "hold-only"
        w = self.weights(dirs, fb, cost_adj)
        every = self.turn["rebalance_every_h"]
        due = last_rebalance is None or (every is not None and now - last_rebalance >= every * 3600)
        out = {s: MarketPlan(p.dir, p.usd, p.units, p.changed_at) for s, p in plans.items()}
        if self.mark:                                      # what each held market is worth now, not when planned
            for s, p in out.items():
                if p.dir and mids.get(s):
                    p.usd = abs(p.units) * mids[s]
        held = sum(p.usd for p in out.values() if p.dir)
        rebalanced = False
        for s in self.markets:
            p, mid = out[s], mids.get(s)
            if not mid:
                continue
            if why[s] == "exit":
                held -= p.usd
                out[s] = MarketPlan(0, 0.0, 0.0, now)
                c = fb.carry(s)
                flip = self.boost_on and self.boost.get(s, 0) != p.dir
                if flip and self.boost.get(s, 0) and self.auto:
                    self.turned[s] = now                 # back in, the other way round, with no cooldown
                reasons.append(f"{s}:exit (carry {'n/a' if c is None else f'{c:+.5f}'}%/h"
                               f"{'; the given direction changed' if flip else ''})")
                continue
            if why[s] == "enter":
                want = min(total_usd * w[s], max(total_usd - held, 0.0), cap_usd.get(s, math.inf))
                if want >= self.alloc["rebalance_min_usd"]:
                    out[s] = MarketPlan(dirs[s], want, dirs[s] * want / mid, now)
                    self.turned.pop(s, None)
                    held += want
                    reasons.append(f"{s}:enter->{'L' if dirs[s] > 0 else 'S'}${want:.0f}")
                continue
            # a resize up pays a new entry on the extra notional: only while the held carry clears the entry bar
            # (the daily rebalance grew an activity-floor $200 SOL to $1,410 at a carry under it; paper 28 Oct)
            pays = self.net_rate((fb.carry(s) or 0.0) * p.dir) - float(self.carry_p.get("entry_margin_pct_h")
                                                                      or 0.0) >= 0
            if self.boost_on:                              # the given direction, at an affordable carry (its entry bar)
                c = fb.carry(s)
                pays = bool(p.dir) and self.boost.get(s, 0) == p.dir and c is not None and c * p.dir >= self.boost_min
            # (13 Dec audit, risk-6: also min_hold_h after a deleverage trim, which keeps changed_at now)
            since = max(p.changed_at, (trimmed_at or {}).get(s, 0.0))
            if p.dir and pays and due and not hold_only and now - since >= self.turn["min_hold_h"] * 3600:
                room = max(total_usd - held, 0.0)
                want = min(total_usd * w[s], p.usd + room, max(cap_usd.get(s, math.inf), p.usd))
                if want - p.usd >= self.alloc["rebalance_min_usd"]:       # only UP, into free room
                    held += want - p.usd
                    out[s] = MarketPlan(p.dir, want, p.dir * want / mid, now)
                    reasons.append(f"{s}:resize->${want:.0f}")
                    rebalanced = True
            if why[s] not in ("hold", "no-carry", "not-boosted") \
                    and not (why[s] in ("carry-too-small", "carry-below-min") and not p.dir):
                reasons.append(f"{s}:{why[s]}")
        if held > total_usd * 1.05:                                # caps shrank (equity fell) past a 5% band
            k = total_usd / held
            for s, p in out.items():
                if p.dir and mids.get(s):
                    out[s] = MarketPlan(p.dir, p.usd * k, p.units * k, p.changed_at)   # min hold keeps running
            reasons.append(f"scaled to cap x{k:.2f}")
        return out, reasons, due and (rebalanced or last_rebalance is None)


def one_way_cost_bps(cfg: dict) -> float:
    """Planning cost of moving $1 of notional one way on BOTH legs: TxFlow maker + the expected hedge cost
    (maker, with hedge_taker_share of fills escalated to a taker IOC + slippage) + legging. Hedge fees are the
    hedge venue's (Lighter Standard 0/0, Hyperliquid 1.5/4.5) unless costs_bps overrides them."""
    d = cfg["dn"]
    c = d["costs_bps"]
    mk, tk = hedge_fees(cfg)
    share = float(c.get("hedge_taker_share", 1.0)) if d["hedge"].get("mode") == "maker_first" else 1.0
    hedge = share * (tk + c["hedge_slip"]) + (1 - share) * mk
    primary = c["tx_maker"] if c.get("primary") is None else float(c["primary"])
    return primary + hedge + c["legging"]


# ------------------------------------------------------------------------------------------------ legs

@dataclass
class Leg:
    name: str                          # "txflow" | "hedge"
    exchange: Exchange
    feed: object                       # books, specs (LighterFeed surface)
    specs: dict[str, MarketSpec]
    risk: LegRisk
    paper: bool = False
    mmr: dict = field(default_factory=dict)   # maintenance margin per market (projections; paper liquidation)
    venue: str = "txflow"              # txflow | lighter | hyperliquid: price rules and the request budget
    limiter: object = None             # Lighter: the account's 60/min SlidingWindow (every send counts)
    funding_paid: float = 0.0          # paper: funding booked by the ledger (live: inside exchange equity)
    breaches: deque = field(default_factory=lambda: deque(maxlen=20))
    down_since: float | None = None

    def __setattr__(self, name, value) -> None:
        # 13 Dec audit, acct-2/risk-3: a paper exchange's liquidation distance must see the funding this leg has paid
        # or received, as the venue's does; it gets it as an offset used only in that distance (equity() stays as
        # it is: Leg.equity() adds funding_paid itself, so nothing is counted twice). Handed over on every change:
        # at construction, where funding is booked, where state is restored, and when the exchange is swapped.
        object.__setattr__(self, name, value)
        if name in ("funding_paid", "exchange", "paper"):
            ex = self.__dict__.get("exchange")
            if ex is not None and hasattr(ex, "funding_offset"):
                ex.funding_offset = float(self.funding_paid) if self.paper else 0.0

    def book(self, sym: str):
        return self.feed.books[sym]

    def mid(self, sym: str) -> float | None:
        return self.feed.books[sym].mid

    def equity(self) -> float | None:
        e = self.exchange.equity()
        return None if e is None else e + (self.funding_paid if self.paper else 0.0)

    def gross(self, markets) -> float:
        return sum(abs(self.exchange.pos_units(s)) * (self.mid(s) or 0.0) for s in markets)

    def px(self, sym: str, raw: float, up: bool) -> float:
        """A limit price on this venue's price grid, rounded up or down (Hyperliquid: 5 significant figures)."""
        sp = self.specs[sym]
        if self.venue == "hyperliquid":
            from ..hyperliquid import round_px
            return round_px(raw, sp.size_dec, up=up)
        return sp.ceil_px(raw) if up else sp.floor_px(raw)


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
    hl_oi_usd_h: float = 0.0           # the same on the hedge venue (Lighter-RH points count it too)
    tvl_usd_h: float = 0.0             # integral of TxFlow equity over time
    hours: float = 0.0
    hours_in_market: float = 0.0
    forced_flattens: int = 0
    maker_edge_usd: float = 0.0        # maker fills vs the mid at the fill (the spread we earned)
    maker_hedge_usd: float = 0.0       # hedge notional filled as maker / as taker (the taker cap counts the latter)
    taker_hedge_usd: float = 0.0
    delever_events: int = 0            # auto-deleverage trims started, and how many had to go taker
    delever_taker_events: int = 0
    delever_cost_usd: float = 0.0      # fees + legging booked while a trim ran (already inside cost_usd)
    delever_usd: float = 0.0           # TxFlow notional trimmed
    worst_liq_tx: float | None = None  # lowest liquidation distance seen this epoch, % (None: never held)
    worst_liq_hl: float | None = None
    activity_trades: int = 0           # plan changes made by the activity floor
    start_equity: float | None = None  # pair equity when the epoch began (transfers adjust it via `rebase`)
    pnl_usd: float = 0.0               # pair equity now - start_equity: the scorecard's net P&L
    # Lighter's hourly Hedge boost (dn_gap.py), counted per market and settled hour from what the pair held when
    # the hour ended. An hour whose settled funding never arrived is in none of them
    boosted_h: float = 0.0             # held in the direction that closed the funding gap
    wrong_h: float = 0.0               # held in the other direction
    nogap_h: float = 0.0               # held while both exchanges settled the same funding: no direction closes it
    flat_h: float = 0.0                # nothing held
    boosted_usd_h: float = 0.0         # primary notional x boosted hours
    held_usd_h: float = 0.0            # primary notional x hours held (boosted, wrong and no gap)
    underhedged_h: float = 0.0         # held hours with a hedge SMALLER than the position (the full boost needs
                                       # "the same size or larger")
    days_traded: set = field(default_factory=set)

    def as_dict(self) -> dict:
        d = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items() if k != "days_traded"}
        d["days_traded"] = sorted(self.days_traded)
        d["avg_oi_usd"] = round(self.oi_usd_h / self.hours, 2) if self.hours else 0.0
        d["avg_hl_oi_usd"] = round(self.hl_oi_usd_h / self.hours, 2) if self.hours else 0.0
        d["cost_usd"] = round(self.tx_fees + self.hl_fees + self.legging_cost - self.funding_tx - self.funding_hl, 4)
        d["funding_usd"] = round(self.funding_tx + self.funding_hl, 4)
        scored = self.boosted_h + self.wrong_h + self.nogap_h + self.flat_h
        d["boosted_share"] = round(self.boosted_h / scored, 4) if scored else None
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
                 tuning_path: Path | None = None, account: str | None = None, hedge_account: str | None = None,
                 volguard=None):
        self.cfg, self.mode, self.tx, self.hl, self.journal = cfg, mode, tx, hl, journal
        self.d = cfg["dn"]
        self.same_book = same_book(cfg)          # two accounts on one order book: see cross_account()
        self.cross_vetoes = 0
        self.markets = list(cfg["markets"])
        self.clock = clock
        self.fb = funding
        e = self.d["entry"]
        self.basis = BasisEMA(e["basis_tau_s"], e["basis_warm_s"], clock)
        self.moves = MoveTracker(clock)
        self.depth = DepthEMA(self.d["depth"]["within_bps"], self.d["depth"]["tau_min"], clock)
        self.lev = {TX: leverage(cfg, TX), HEDGE: leverage(cfg, HEDGE)}
        self.hedge_lev_cap = leg_risk_params(cfg, HEDGE)["leverage_cap"]     # dn.leverage.hedge x headroom
        self.hedge_account = str(hedge_account) if hedge_account is not None else None
        self.vg = volguard                           # lbot/volguard.py (shared core): pre-event pair advice
        self.why: dict[str, str] = {s: "" for s in self.markets}             # the reason behind each market's orders
        self.delever: dict | None = None             # an auto-deleverage in progress (see _delever_guard)
        self._delever_at = -1e18
        self.collateral: dict | None = None          # the active collateral-imbalance alert
        self._collateral_said = -1e18
        self._paper_transit: list[tuple[float, str, float]] = []   # paper only: (arrives at, leg, USD), paper_move()
        self.activity_at = -1e18                     # last plan change made by the activity floor
        self._activity_short_said = -1e18
        self._act_last: dict[str, tuple[str, float]] = {}   # sym -> ("in"|"out", when): no cycling
        self._depth_at = 0.0
        self._budget_skip_said = 0.0
        self._below_since: dict[str, float | None] = {}   # held carry below carry.exit_below_pct_h since
        self._shortfall: dict[str, tuple[float, float]] = {}  # sym -> (carry given up under the level, %·h; at)
        self._last_take: dict[str, float] = {}           # sym -> last taker IOC sent (entry.taker_gap_s)
        self._fill_mid: dict[str, tuple[float, float]] = {}   # sym -> (mid at the last primary fill, when)
        self._loss_seen: float | None = None             # pair loss past the limit since (dn.loss_confirm_s)
        self._loss_carry: tuple[float, float, float] | None = None   # (seen, old day's start, until): clock-5
        # 13 Dec, O1: both are saved. A pending _loss_seen read back from the state file, (seen, its UTC day, that
        # day's start equity), until the first trusted equity judges it; and whether _loss_carry was read back (it
        # then waits for a trusted equity instead of expiring at `until` while the restarted feeds come up). _day
        self._loss_restored: tuple[float, str, float] | None = None
        self._carry_restored = False
        self._basis_wait: dict[tuple[str, int], float] = {}   # (sym, order sign) -> waiting for a timed basis since
        self.hedge_fail: dict[str, tuple[int, float]] = {}   # sym -> (venue refusals in a row, retry not before)
        self._trim_wait: dict[str, tuple[float, int, float]] = {}   # sym -> (position, tries, not before): ops-3
        self._delever_last_ratio = 1e9                   # worst distance / T when the last trim finished
        self.trimmed_at: dict[str, float] = {}           # risk-6: sym -> last deleverage trim of its plan
        self._down_trim_said = 0.0
        self._one_sided_trim_said: dict[str, float] = {}   # 13 Dec audit 5, csafe-3: sym -> last 'one-sided' log
        self._one_sided_since: dict[str, float] = {}       # csafe-3 review: sym -> its urgent trim waits since
        self._no_book_said: dict[str, float] = {}          # 13 Dec audit 6, rev2-4: sym -> last 'exit held' log
        self._calendar_said = 0.0
        self._journal_said: float | None = None          # disk-1: when 'journal cannot write' was last logged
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
        # 13 Dec audit 6, rev2-1: per naked episode (cleared with naked_since): work already cancelled; a forced
        # flatten not yet counted because its cut could not be sent; the last 'cannot cut' log
        self._leg_cancelled: set[str] = set()
        self._leg_uncounted: set[str] = set()
        self._leg_stuck_said: dict[str, float] = {}
        self.cooldown_until = 0.0
        self.exit_all = False                           # console `exit` / loss halt: targets 0 until `resume`
        self.urgent_flatten = False                      # outage flatten (paused until `resume`)
        # 12 Dec audit 3, console-1: the flatten of a loss halt carried over 00:00 UTC, in its own flag so that a
        # console `kill` (which sets pair_risk.flatten False) cannot stop it; only `resume` clears it
        self.loss_flatten = False
        self.flattening = False                          # main loop: a flatten is in progress (hedges reduce only)
        self.stopped = False                             # STOP handled (cancels sent)
        self.disabled: set[str] = set()
        self.ledger = Ledger(epoch=epoch_start(clock()))
        self.ledgers: list[dict] = []
        # 12 Dec audit 2, clock-1: the archived weeks' Ledger objects, so an hour paid in a week that has since
        # ended (settled late, after a sleep or a restart) is still booked into that week; and the weeks so changed
        self._closed: dict[float, Ledger] = {}
        self._late: set[float] = set()
        self.pieces: dict[str, deque[TxPiece]] = {s: deque() for s in self.markets}
        self._cid = int(clock() * 1000) * 100
        self._last_tick = clock()
        self._last_status = 0.0
        self._last_ledger_write = 0.0
        self._funding_hour: int | None = None
        # Two Lighter exchanges: what both SETTLED for each hour (dn_app reads it a little after the hour). The
        # pair books its funding at it, counts its hours against Lighter's hourly Hedge boost, and with
        # dn.boost.auto takes its directions from it (dn_gap.py)
        self.fund_settled = bool(self.d["funding"].get("settled"))
        self.gap_auto = boost_auto(cfg)                  # (window_h, lead), or None: the directions stay as given
        self.settle_on = settled_feed(cfg)
        self.settled: dict[tuple[str, str], dict[int, tuple[float, float]]] = {}   # (venue, sym) -> hour (epoch
        #                                                  s) -> (percent per hour, USD per unit), + = longs paid
        self._gap_new: set[str] = set()                  # markets with settled hours not looked at yet
        self.gap_hour: dict[str, int] = {}               # sym -> the last settled hour its direction is based on
        self.gap_lead: dict[str, int] = {}               # sym -> hours of the window with the primary's funding
        #                                                  higher, minus hours with it lower
        self.boost_manual: set[str] = set()              # markets whose direction the console set: left alone
        self._fund_pending: dict[int, dict] = {}         # change of hour (epoch s) -> what each leg held then
        # polled funding, paper legs (13 Dec audit, acct-3): (leg, sym) -> (hours owed, units held), _book_owed
        self._fund_owed: dict[tuple[str, str], tuple[int, float]] = {}
        self._vetoes: dict[str, float] = {}
        self._refused: dict[tuple, tuple[str, float]] = {}    # (leg, sym, tag) -> the gate's last veto (reason, at)
        self.hedge_refused: dict[str, tuple[str, float]] = {}   # sym -> (why the gate will not hedge this net, at)
        self._hedge_noted: dict[str, float] = {}         # sym -> when an unsent hedge was last journalled
        self._was_loss_halted = False
        self.wake = asyncio.Event()
        self.state_path = state_path
        # paper.resume: the two simulated accounts and the run's clock are part of the saved state, so a paper run
        # goes on after a restart instead of starting again from its opening balances
        self.paper_resume = mode == "paper" and bool((cfg.get("paper") or {}).get("resume")) and state_path is not None
        self.run_info: dict = {}                         # {"started", "deadline", "hours"} of this run (dn_app)
        self.resumed: dict | None = None                 # what _load_state put back, for the start record
        self._paper_dirty = False                        # an account changed since the last save
        self._paper_saved = 0.0
        self._save_fail_said = -1e18                     # cstate-1: last 'could not persist' log (once a minute)
        self._frozen_until = -1e18                       # heartbeats: grace after the whole process stood still
        self.load_error = False                          # the state file was there and could not be loaded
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
            if self.paper_resume and d.get("paper"):     # first: it raises before it changes anything
                self._restore_paper(d["paper"])
                self.run_info = dict(d.get("run") or {})
                self.resumed = {"saved_at": d.get("saved_at"),
                                "units": {l.name: {s: l.exchange.pos_units(s) for s in self.markets}
                                          for l in (self.tx, self.hl)}}
                self._restore_funding(d)
            elif self.mode != "paper":
                # 13 Dec audit, crash-2: testnet/live keep an hour noted before a restart (it was never booked or
                # scored). Paper without paper.resume opens new accounts, which did not hold it: as before
                self._restore_funding(d)
            self._restore_boost(d.get("boost"))
            for s, p in (d.get("plans") or {}).items():
                if s in self.plans:
                    self.plans[s] = MarketPlan(int(p["dir"]), float(p["usd"]), float(p["units"]), float(p["changed_at"]))
            # 13 Dec audit, risk-6: the last trim of each plan (a file written before this has none: nothing held back)
            ta = d.get("trimmed_at")
            self.trimmed_at = {}
            # 13 Dec audit 5, cstate-3: read per entry. A null or non-finite one (a hand-edited file, a later writer)
            # costs that entry only: read whole, it made the file unreadable and a paper.resume run started over
            for k, v in (ta.items() if isinstance(ta, dict) else ()):
                if k not in self.plans:
                    continue
                try:
                    t = float(v)
                except (TypeError, ValueError):
                    t = math.nan
                if math.isfinite(t):
                    self.trimmed_at[k] = t
                else:
                    log.warning("the saved last trim of %s is unreadable (%r): dropped", k, v)
            # 12 Dec audit, gaprule-2: the exits made by a turn of the hourly rule, so the way back in after a restart
            # still skips reentry_cooldown_h. A file written before this has no "turned": nothing to restore. It is
            # compared exactly with the plan's changed_at, also saved (JSON keeps a float exactly)
            self.planner.turned = {k: float(v) for k, v in (d.get("turned") or {}).items() if k in self.plans}
            self.last_rebalance = d.get("last_rebalance")
            self.cooldown_until = float(d.get("cooldown_until", 0.0))
            self.exit_all = bool(d.get("exit_all", False))
            self.disabled = set(d.get("disabled") or [])
            self.hold_only = d.get("hold_only")
            self.taker_day = list(d.get("taker_day") or ["", 0.0])
            self.activity_at = float(d.get("activity_at", -1e18))
            self.fb.restore(d.get("funding") or {})
            # 13 Dec audit, risk-5: the realised move of the last hour (T). A file written before this has none: the
            # tracker starts empty, as before. Anything unreadable here costs the minutes only, never the state file
            try:
                if isinstance(d.get("moves"), dict):
                    self.moves.restore({s: v for s, v in d["moves"].items() if s in self.plans})
            except (TypeError, ValueError, OverflowError):  # cstate-3: int() of an Infinity minute raises OverflowError
                self.moves.bars.clear()
                self.moves.first.clear()
                log.warning("the saved 1 h moves are unreadable: T warms up again from now")
            # 13 Dec audit 5, sim-2: the basis average, only when its last observation is at most entry.basis_warm_s
            # old (BasisEMA.restore). A file written before this has none: cold, as before. Anything unreadable costs
            # the average only (cold start), never the state file
            try:
                if isinstance(d.get("basis"), dict):
                    self.basis.restore({s: v for s, v in d["basis"].items() if s in self.plans})
            except Exception:  # noqa: BLE001 - a bad average costs the average only
                for x in (self.basis.ema, self.basis.var, self.basis.last, self.basis._t, self.basis._since):
                    x.clear()
                log.warning("the saved basis average is unreadable: it warms up again from now")
            self._act_last = {k: (str(v[0]), float(v[1])) for k, v in (d.get("act_last") or {}).items()}
            # the level exit's clock and shortfall survive a restart, which used to postpone the exit (audit 9, N6).
            # Kept at any age: after a long downtime the carry EMA is re-seeded from settled history (seed_h), so if
            # the premium is still under the level the exit is due at once, and if it recovered the clock clears at
            # the first plan (audit 10, F2)
            self._below_since = {k: float(v) for k, v in (d.get("below_since") or {}).items() if v and k in self.plans}
            self._shortfall = {k: (float(v[0]), self.clock()) for k, v in (d.get("shortfall") or {}).items()
                               if k in self._below_since}
            self.why.update({k: str(v) for k, v in (d.get("why") or {}).items() if k in self.why})
            self._restored_down = {k: float(v) for k, v in (d.get("down_since") or {}).items()
                                   if v and self.clock() - float(v) < 2 * 3600}   # older: stale (audit-3 L2)
            self._restore_loss(d)                        # 13 Dec, O1
            self._restore_closed(d.get("closed"))        # 13 Dec audit, crash-4 (no key: nothing, as before)
            L = d.get("ledger") or {}
            if L.get("epoch") == self.ledger.epoch:         # same points epoch: keep counting (audit-2 N9)
                for k, v in L.items():
                    if k == "days_traded":
                        self.ledger.days_traded = set(v)
                    elif hasattr(self.ledger, k) and k not in ("avg_oi_usd", "cost_usd"):
                        setattr(self.ledger, k, v)
            else:
                self._archive_saved(L)
            if d.get("paused"):                          # a kill / STOP / outage pause survives a restart
                self.pair_risk.paused = str(d["paused"])
                self.pair_risk.flatten = bool(d.get("flatten", False))
                # 12 Dec audit 2, exits-4: the outage flatten goes on after a restart, or the hedger re-opens the leg
                # it had just closed. Only together with its pause: `resume` clears both, so a flag can never
                # outlive the pause it came with. A file written before this has no key: False, as before
                self.urgent_flatten = bool(d.get("urgent_flatten", False))
                # 12 Dec audit 3, console-1: the carried loss halt's flatten, the same way (no key: False)
                self.loss_flatten = bool(d.get("loss_flatten", False))
                # and from the first tick: the safety loop hedges before the main loop's first _trade sets this, and
                # a hedge that does not reduce must not re-open the leg being closed
                self.flattening = self.urgent_flatten or self.pair_risk.flatten or self.loss_flatten
            elif self.exit_all and d.get("loss_flatten"):
                # 13 Dec audit 6, review E (noted-5): a same-day loss halt's flatten comes with exit_all and no pause
                # (`resume` alone clears either). Read only with a pause, a restart after 00:00 UTC, when the roll
                # has cleared loss_halt, dropped the flatten under way and the halt's positions went out by maker
                # exits. A file written before noted-5 never has the flag without its pause: nothing changes there
                self.loss_flatten = True
                self.flattening = True
            # 13 Dec audit, crash-1: a leg's rate-limit halt stays until `resume`, across a restart too, in every mode.
            # A file written before this has no key: no halt, as before
            rh = d.get("rate_halt")
            for leg in (self.tx, self.hl):
                if isinstance(rh, dict) and rh.get(leg.name):
                    leg.risk.rate_halt = str(rh[leg.name])
                    # 13 Dec audit 5, cstate-2: the process that took it said HALT once; a restarted one said nothing,
                    # and status read "halt no" while that leg opens nothing
                    log.warning("%s leg is still rate-halted from before the restart (%s): no entries on it until "
                                "`resume` clears it", leg.name, leg.risk.rate_halt)
            log.info("dn state restored from %s: %s paused=%s", self.state_path,
                     {s: p.__dict__ for s, p in self.plans.items()}, self.pair_risk.paused)
        # (13 Dec audit 5, cstate-3: OverflowError too, an int() of a saved Infinity: uncaught, the bot could not start)
        except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError):
            log.exception("dn state file unreadable: starting from the venues' positions, PAUSED")
            self.pair_risk.paused = "dn state file unreadable: check positions, then `resume`"
            self.load_error = True                       # paper.resume: dn_app starts a fresh run instead

    def _restore_loss(self, d: dict) -> None:
        """13 Dec, O1: the pending daily-loss check as saved: _loss_seen with its UTC day and that day's start
        equity, and clock-5's _loss_carry. Their times are wall time (self.clock is time.time, as `now` in _day), so
        they come back as they are. Neither halts on its own: _day judges them on the first trusted equity after the
        restart. A file written before this has neither key; a value that cannot be read is dropped with a warning
        and never makes the state file unreadable (that would pause the bot)."""
        try:
            c = d.get("loss_carry")
            if c is not None:
                if not isinstance(c, list) or len(c) != 3:
                    raise ValueError(c)
                seen, ref, until = (float(x) for x in c)
                if not all(math.isfinite(x) for x in (seen, ref, until)):
                    raise ValueError(c)
                self._loss_carry, self._carry_restored = (seen, ref, until), True
        except (TypeError, ValueError):
            log.warning("the saved loss check carried over 00:00 UTC is unreadable: dropped")
        try:
            s = d.get("loss_seen")
            if s is not None:
                if not isinstance(s, list) or len(s) != 3 or not isinstance(s[1], str):
                    raise ValueError(s)
                seen, ref = float(s[0]), float(s[2])
                if not (math.isfinite(seen) and math.isfinite(ref)):
                    raise ValueError(s)
                self._loss_restored = (seen, s[1], ref)
        except (TypeError, ValueError):
            log.warning("the saved pending loss check is unreadable: dropped")

    def _archive_saved(self, L: dict) -> None:
        """12 Dec audit 2, clock-2: a saved ledger of a week that has ended since (a restart over Monday 00:00 UTC)
        is archived and journalled as that week's `epoch` record, not dropped: it holds what the week gathered
        since its last 5-minute `ledger` record, and the restored hours of that week are booked into it (clock-1).
        Anything unreadable is logged and dropped as before: it must never make the state file unreadable."""
        try:
            e = L.get("epoch")
            if not isinstance(e, (int, float)) or isinstance(e, bool) or not e < self.ledger.epoch:
                return                                   # none, or not an older week: dropped, as before
            old = Ledger(epoch=float(e))
            for k, v in L.items():                       # the same fields as the restore of the current week
                if k == "days_traded":
                    old.days_traded = set(v)
                elif k != "epoch" and k in Ledger.__dataclass_fields__:
                    setattr(old, k, v)
            old.as_dict()                                # a bad value fails here, before anything is kept
            self._archive(old)
            log.info("the saved ledger is of the week of %s, ended since: archived",
                     datetime.fromtimestamp(old.epoch, timezone.utc).strftime("%Y-%m-%d"))
        except Exception:  # noqa: BLE001 - a bad old ledger costs that ledger only
            log.exception("the saved ledger of an ended week is unreadable: dropped")

    def _restore_closed(self, cl) -> None:
        """13 Dec audit, crash-4: the ended weeks that a restored noted hour still belongs to (save_state's "closed"),
        rebuilt so the hour is booked into its own week after a restart; before, it went to the new week. Not
        journalled again: _close_late writes the corrected `epoch` record once the hour is booked. A week that no
        restored hour belongs to, that is not older than this week, or that is already archived (_archive_saved) is
        left out. Anything unreadable is logged and dropped: it must never make the state file unreadable."""
        if not isinstance(cl, dict):
            return
        wanted = {epoch_start(ts - 1) for ts in self._fund_pending}
        for k, v in cl.items():
            try:
                e = float(k)
                if e not in wanted or not e < self.ledger.epoch or e in self._closed:
                    continue
                old = Ledger(epoch=e)
                for f, x in v.items():                   # the same fields as _archive_saved
                    if f == "days_traded":
                        old.days_traded = set(x)
                    elif f != "epoch" and f in Ledger.__dataclass_fields__:
                        setattr(old, f, x)
                self.ledgers.append(old.as_dict())       # a bad value fails here, before anything is kept
                self._closed[e] = old
            except Exception:  # noqa: BLE001 - a bad old week costs that week only
                log.exception("a saved ended week is unreadable: dropped")

    def _restore_funding(self, d: dict) -> None:
        """paper.resume: the hours that pass while a paper bot is down are booked once it is back (its accounts
        stood still meanwhile), and an hour noted but not yet settled keeps the positions noted with it. Testnet and
        live (13 Dec audit, crash-2): the hour noted but not yet settled is still booked and scored, and an hour
        passed while down is noted with the venue's positions (the last one only, as after a sleep). A noted hour
        older than FUNDING_BACK_H is dropped (an old file books no ancient hours). paper.resume on the polled-rate
        path (13 Dec audit, acct-1): only the hour count, so the hours passed while down are booked (_book_owed).
        Anything unreadable here is dropped: it must never cost the saved run."""
        if d.get("funding_hour") is None or not (self.settle_on or self.paper_resume):
            return
        try:
            hour = int(d["funding_hour"])
            pending = {}
            oldest = (int(self.clock() // 3600) - FUNDING_BACK_H) * 3600
            for k, v in ((d.get("fund_pending") or {}) if self.settle_on else {}).items():
                if int(k) < oldest:
                    continue
                m = {s: {"u": [float(x) for x in e["u"]], "mid": list(e["mid"]), "r": list(e["r"])}
                     for s, e in v["m"].items() if s in self.plans}
                if m:
                    pending[int(k)] = {"at": self.clock(), "m": m}      # the wait for its record starts again
        except (KeyError, TypeError, ValueError, OverflowError):     # (cstate-3: an Infinity hour)
            log.warning("the saved funding hours are unreadable: funding is booked from this hour on")
            return
        self._funding_hour, self._fund_pending = hour, pending

    def _restore_boost(self, bs: dict | None) -> None:
        """dn.boost.auto: the hourly rule goes on from the direction it had, and from the hour it had seen."""
        if self.gap_auto is None or not isinstance(bs, dict):
            return
        try:
            dirs = {s: int(v) for s, v in (bs.get("dirs") or {}).items() if s in self.planner.boost}
            hours = {s: int(h) for s, h in (bs.get("hour") or {}).items() if s in dirs}
            leads = {s: int(v) for s, v in (bs.get("lead") or {}).items() if s in hours}
            manual = {str(s) for s in (bs.get("manual") or []) if s in dirs}
        except (TypeError, ValueError, OverflowError):                # (cstate-3: an Infinity hour)
            return
        for s, v in dirs.items():
            if v in (1, -1, 0) and (s in hours or s in manual):   # a direction with no settled hour behind it
                self.planner.boost[s] = v                         # and not set on the console is the config's
        self.gap_hour, self.gap_lead, self.boost_manual = hours, leads, {s for s in manual if dirs[s] in (1, -1, 0)}
        for s in sorted(self.boost_manual):
            log.warning("direction of %s was set on the console and stays as set; `boost %s auto` hands it back to "
                        "the hourly rule", s, s)

    def _restore_paper(self, p: dict) -> None:
        """paper.resume: both simulated accounts come back as save_state() left them, or neither does."""
        from ..paper import PaperExchange
        legs = [(leg, p["legs"][leg.name]) for leg in (self.tx, self.hl)]
        if not all(leg.paper and isinstance(leg.exchange, PaperExchange) for leg, _ in legs):
            raise TypeError("paper.resume needs two paper exchanges")
        transit = [(float(at), str(name), float(usd)) for at, name, usd in p.get("transit") or []]
        paid = [float(d.get("funding_paid", 0.0)) for _, d in legs]
        if any(name not in (TX, HEDGE) for _, name, _ in transit) or not all(math.isfinite(x) for x in paid):
            raise ValueError("the saved paper accounts are not readable")
        keep = [(leg.exchange.capital, leg.exchange.book) for leg, _ in legs]
        try:
            for leg, d in legs:
                leg.exchange.restore(d["account"])
        except Exception:
            for (leg, _), (cap, book) in zip(legs, keep):
                leg.exchange.capital, leg.exchange.book = cap, book
            raise
        for (leg, _), x in zip(legs, paid):
            leg.funding_paid = x
        self._paper_transit = transit

    def save_state(self) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            state = {"plans": {s: p.__dict__ for s, p in self.plans.items()},
                     "trimmed_at": self.trimmed_at,                      # 13 Dec audit, risk-6
                     "last_rebalance": self.last_rebalance, "cooldown_until": self.cooldown_until,
                     "exit_all": self.exit_all, "disabled": sorted(self.disabled),
                     "paused": self.pair_risk.paused, "flatten": self.pair_risk.flatten,
                     "urgent_flatten": self.urgent_flatten,              # 12 Dec audit 2, exits-4
                     "loss_flatten": self.loss_flatten,                  # 12 Dec audit 3, console-1
                     "rate_halt": {l.name: l.risk.rate_halt for l in (self.tx, self.hl)},   # 13 Dec audit, crash-1
                     "down_since": {l.name: l.down_since for l in (self.tx, self.hl)},
                     "hold_only": self.hold_only, "taker_day": self.taker_day,
                     "activity_at": self.activity_at, "funding": self.fb.dump(),
                     "act_last": self._act_last, "why": self.why,
                     "below_since": self._below_since, "shortfall": self._shortfall,
                     "turned": dict(self.planner.turned),                # 12 Dec audit, gaprule-2
                     # 13 Dec, O1: the pending loss check (one read back and not judged yet is kept as it came).
                     # Under the day's loss halt _loss_seen stays set (the loss is still there) but is no longer
                     # pending: the halt was taken. Saved, a restart over 00:00 UTC would take it a second time
                     # (review of O1), where a process left running starts the new day trading
                     "loss_seen": ([self._loss_seen, self.pair_risk.day_key, self.pair_risk.start_equity]
                                   if self._loss_seen is not None and self.pair_risk.day_key is not None
                                   and not self.pair_risk.loss_halt
                                   else list(self._loss_restored) if self._loss_restored is not None else None),
                     "loss_carry": list(self._loss_carry) if self._loss_carry is not None else None,
                     "moves": self.moves.dump(),                         # 13 Dec audit, risk-5
                     "basis": self.basis.dump(),                         # 13 Dec audit 5, sim-2
                     "ledger": self.ledger.as_dict()}
            if self.gap_auto is not None:
                state["boost"] = {"dirs": dict(self.planner.boost), "hour": self.gap_hour, "lead": self.gap_lead,
                                  "manual": sorted(self.boost_manual)}
            if self.settle_on:
                state["funding_hour"] = self._funding_hour
                state["fund_pending"] = {str(k): v for k, v in self._fund_pending.items()}
                # 13 Dec audit, crash-4: an ended week that a noted hour still belongs to (the hour paid at Monday
                # 00:00), kept until that hour is booked: the first save after the roll holds the new week's ledger
                closed = sorted({epoch_start(ts - 1) for ts in self._fund_pending} & set(self._closed))
                if closed:
                    state["closed"] = {str(e): self._closed[e].as_dict() for e in closed}
            elif self.paper_resume:
                state["funding_hour"] = self._funding_hour   # 13 Dec audit, acct-1: polled funding (_restore_funding)
            if self.paper_resume:
                state["paper"] = {"legs": {l.name: {"account": l.exchange.snapshot(), "funding_paid": l.funding_paid}
                                           for l in (self.tx, self.hl)},
                                  "transit": [list(x) for x in self._paper_transit]}
                state["run"] = self.run_info
                state["run_key"] = paper_run_key(self.cfg)
                state["saved_at"] = self.clock()
            # every mode (13 Dec audit, crash-3: tick() saves on the dirty flag in every mode; never cleared outside
            # paper.resume, it would save on every tick)
            self._paper_dirty, self._paper_saved = False, self.clock()
            # 13 Dec audit, disk-2: flushed to the disk before the rename (a power cut just after a save left a file of
            # NULs, and the paper run started over); the 3 tries on a reader's lock are in atomic_write now
            atomic_write(self.state_path, json.dumps(state))
        except OSError:
            # 13 Dec audit 5, cstate-1: the flag is cleared before the write, so a write that failed (a reader's lock
            # through all 3 rename tries, a full disk) was not tried again 2 s later. Set back; _paper_saved stays
            # stamped, so the retry comes every 2 s (not every tick), and the log says it at most once a minute
            self._paper_dirty = True
            now = self.clock()
            if due(now, self._save_fail_said, 60.0):
                self._save_fail_said = now
                log.exception("could not persist dn state")

    def sync_plans_to_positions(self) -> None:
        """At start: the venues' positions are the truth. A market held in the opposite direction to the saved
        plan (or with no plan) adopts the held direction; min hold restarts from now. Two exceptions keep the saved
        plan, so the bot goes on doing what it was doing before the restart:
        - dust: a position the venue itself would not take as one order (12 Dec review of ba8dcc4). Adopted, it set
          a plan in the dust's direction; left alone, goal_units' dust rule handles it as it did before the restart.
        - a turn under way (12 Dec audit, gaprule-1): the bot had decided (a saved plan, changed_at set) to leave a
          direction that the fixed-direction / hourly rule no longer wants. Adopting the remainder dated it now, and
          the min hold then held the unwanted direction min_hold_h more instead of closing it. Without a saved plan,
          or when the rule wants the held direction, the position is adopted as before."""
        now = self.clock()
        for s in self.markets:
            u = self.tx.exchange.pos_units(s)
            p = self.plans[s]
            if u and sgn(u) != p.dir:
                mid = self.tx.mid(s) or 0.0
                sp = self.tx.specs[s]
                size = sp.floor_sz(abs(u))
                # without a mid only the venue's size minimum can be checked (a real position is never skipped)
                if size < sp.min_base * (1.0 - 1e-9) or (mid > 0 and not self.venue_takes(self.tx, s, size, mid)):
                    log.warning("dn: %s held %+.6f on TxFlow: dust under the venue's minimum order, plan kept "
                                "(dir %+d)", s, u, p.dir)
                    continue
                pl = self.planner
                if p.changed_at > 0 and pl.boost_on and pl.boost.get(s, 0) != sgn(u):
                    log.warning("dn: %s held %+.6f on TxFlow, a direction the rule has left: plan kept (dir %+d), "
                                "the remainder is still closed", s, u, p.dir)
                    continue
                self.plans[s] = MarketPlan(sgn(u), abs(u) * mid, u, now)
                self.planner.turned.pop(s, None)         # a new plan: no turn's exit is pending for it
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
        """The resting maker hedge, unless it has been 'cancelling' longer than hedge.ghost_s: then the cancel's
        answer was lost (a dropped socket, a cancel of an order already gone) and it is reported once and ignored,
        so a ghost can block neither hedging nor the legging guard (audit-4 H1). If it does still fill, the pair is
        over-hedged by at most that order, and the next hedge takes it back."""
        cid = self.mhedge.get(sym)
        o = self.hl.exchange.order(cid) if cid is not None else None
        if cid is not None and o is None:
            self.mhedge[sym] = None
        if o is not None and o.status == "cancelling":
            since = o.cancel_at if o.cancel_at else o.modified
            if self.clock() - since > self.d["hedge"]["ghost_s"]:
                if cid not in self._stale_hedge_logged:
                    self._stale_hedge_logged.add(cid)
                    log.critical("maker hedge %s on %s still 'cancelling' after %.0f s: treating it as gone", cid,
                                 sym, self.clock() - since)
                    self.journal.write("ghost_hedge", sym=sym, cid=cid)
                self.mhedge[sym] = None
                return None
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

    def min_usd(self, leg: Leg, sym: str, mid: float | None = None) -> float:
        """The smallest order we send on this venue for `sym`, USD at `mid` (the price the caller values its size
        at): hedge.min_usd, the venue's min quote with 5% to spare, and its min base size at that price exactly
        (Lighter-RH BTC: 0.0002 = about $16; audit 5, M2).
        12 Dec audit, hedge-4: min_base is a size in UNITS, and the venue takes an order of exactly min_base at any
        price, so it is not padded: padded by 5% in dollars, an order of exactly min_base (one step where the step is
        the minimum, Lighter Core BTC) was refused by the bot. The 5% stays on the venue's USD minimum (the order
        carries its own price, not the mid), which keeps this at or above venue_takes' 1% there. A caller that
        compares a size of one leg with the other leg's minimum passes its own mid, so min_base is compared in
        units."""
        sp = leg.specs[sym]
        mid = mid or leg.mid(sym) or 0.0
        return max(float(self.d["hedge"]["min_usd"]), 1.05 * sp.min_quote, sp.min_base * mid)

    def venue_min_usd(self, leg: Leg, sym: str) -> float:
        """The venue's own minimum order, USD, without our padding: below it a position is dust no venue trades."""
        sp = leg.specs[sym]
        return max(sp.min_quote, sp.min_base * (leg.mid(sym) or 0.0))

    def venue_takes(self, leg: Leg, sym: str, size: float, mid: float | None = None) -> bool:
        """Would the venue itself take an order of `size` (no padding of ours)? min_base exactly; min_quote with 1% to
        spare, because the order carries its own price (a buy rests at the bid, an IOC sells within its slip), not the
        mid (12 Dec review: compared at the mid, a buy closing a short could be refused a hair under min_quote)."""
        sp = leg.specs[sym]
        mid = mid or leg.mid(sym) or 0.0
        return size > 0 and size >= sp.min_base * (1.0 - 1e-9) and size * mid >= sp.min_quote * 1.01

    def on_pair_grid(self, sym: str, units: float) -> bool:
        """Is `units` a whole number of pair steps (a size the hedge leg can match to the unit)?"""
        g = self.pair_step(sym)
        return abs(abs(units) / g - round(abs(units) / g)) < 1e-6

    def tol(self, sym: str) -> float:
        """Net delta below this is not a naked leg: legging.tolerance_usd, or the hedge venue's minimum order when
        that is larger (a residual the venue would refuse to trade cannot be hedged, so it must not count).
        12 Dec audit, hedge-4: that minimum is the smallest hedge _hedge will actually send: min_usd rounded UP to
        the hedge's step, valued at the hedge mid as _hedge values it. _hedge floors the net to its step, so a net
        above this always floors to a size it trades, and a net below it never does: "naked" and "tradable" are the
        same line (with the padded min_base, a net of 1.05 to 2 steps was naked but never hedged, and always ended in
        a legging flatten). The line holds at the hedge mid: _legging_guard values the net there too."""
        floor = self.min_usd(self.hl, sym)
        sp, mid = self.hl.specs[sym], self.hl.mid(sym) or 0.0
        if mid > 0:
            k = math.ceil(floor / mid / sp.step - 1e-9)
            if sp.sz_f(k) * mid < floor:                 # a float hair under the minimum: one step more
                k += 1
            floor = sp.sz_f(k) * mid
        return max(float(self.d["legging"]["tolerance_usd"]), floor)

    def naked_usd(self, sym: str) -> float:
        mid = self.hl.mid(sym) or self.tx.mid(sym) or 0.0
        return abs(self.tx.exchange.pos_units(sym) + self.hl.exchange.pos_units(sym)) * mid

    def leg_gross(self, leg: Leg) -> float:
        return leg.gross(self.markets)

    def leg_label(self, leg: Leg) -> str:
        """What the owner calls this leg's account. Two legs on one venue (two Lighter accounts: Robinhood Chain and
        Core, or two on one exchange) would both read "lighter", so those say which leg and which exchange."""
        if self.tx.venue != self.hl.venue:
            return leg.venue
        env = self.d.get("primary_env") if leg is self.tx else self.d.get("hedge_env")
        return f"{'primary' if leg is self.tx else 'hedge'} ({env})"

    # ------------------------------------------------------------------ liquidation distance, deleverage threshold
    def advice(self):
        """The volatility guard's pre-event pair advice (None outside an event window, or with no guard)."""
        if self.vg is None:
            return None
        try:
            return self.vg.pair_advice(self.clock())
        except Exception:  # noqa: BLE001 - advice is optional; a broken calendar must not stop the bot
            log.exception("volguard pair_advice failed: ignoring it")
            return None

    def vg_reasons(self, sym: str) -> list[str]:
        """The volatility guard's blocks for `sym` ("event:CPI", "window:us-open", "vol:range", ...): no new
        entries, flips or rebalances while any holds. Off by default (docs/volatility.md); never closes anything."""
        if self.vg is None:
            return []
        try:
            return list(self.vg.reasons(sym, self.clock()))
        except Exception:  # noqa: BLE001
            log.exception("volguard reasons failed: ignoring it")
            return []

    def threshold_pct(self, sym: str) -> float:
        """T: the liquidation distance below which both legs get trimmed. move_k x the market's realised 1 h move
        (until warm_min of prices are in: default_move_pct), within [min_pct, max_pct]. Ahead of a scheduled event
        (volguard pair advice) T / adl_scale: trims start earlier, before the realised move has caught up."""
        dl = self.d["deleverage"]
        mv = self.moves.range_pct(sym) if self.moves.warm_min(sym) >= dl["warm_min"] else None
        mv = max(mv or 0.0, 0.0) if mv is not None else float(dl["default_move_pct"])
        t = max(dl["move_k"] * mv, dl["min_pct"])
        adv = self.advice()
        if adv is not None and 0 < adv.adl_scale <= 1:
            t /= adv.adl_scale
        return min(t, dl["max_pct"])

    def proj_liq_pct(self, leg: Leg, sym: str, add_usd: float) -> float | None:
        """The leg's liquidation distance after adding `add_usd` of notional to `sym`, cross margin, on a move of
        every market of the leg together: (equity - sum mmr_i x notional_i) / the leg's gross after the order (13 Dec
        audit, risk-2: the notional of `sym` alone let a second same-side market in under the joint floor; with one
        market held the number is the same). When the venue reports a distance for the held market, its implied
        maintenance is used instead of the configured rates."""
        eq = leg.equity()
        mid = leg.mid(sym)
        if eq is None or eq <= 0 or not mid:
            return None
        n_sym = abs(leg.exchange.pos_units(sym)) * mid
        ld = leg.exchange.liq_distance_pct(sym)
        if ld is not None and n_sym > 0 and ld < 50.0:   # a far (or capped: paper says 100%) distance tells nothing
            mm = max(0.0, eq - ld / 100.0 * n_sym)           # about maintenance: use the configured rates then
        else:
            mm = sum(abs(leg.exchange.pos_units(s)) * (leg.mid(s) or 0.0) * leg.mmr.get(s, 0.012) for s in self.markets)
        mm += add_usd * leg.mmr.get(sym, 0.012)
        tot = leg.gross(self.markets) + add_usd
        return None if tot <= 0 else (eq - mm) / tot * 100.0

    def leg_liq_pct(self, leg: Leg) -> float | None:
        """13 Dec audit, risk-1: the leg's distance to liquidation on a move of ALL its markets together against it.
        The account is cross margined, so liquidation is an account event: (equity - maintenance) / the leg's whole
        gross (conservative: it treats every market as on the same side). Two equal same-side markets that each read
        68% alone are about 34% from it together. Maintenance is the largest that the venue's distances of the held
        markets imply (readings below 50%), or comes from the configured rates when every held market reads 50% or
        more (a far or capped distance tells nothing). None with fewer than two held markets (the per-market distance
        is then the same number) or when equity or a held market's mark is unknown."""
        held = [s for s in self.markets if leg.exchange.pos_units(s)]
        eq = leg.equity()
        if len(held) < 2 or eq is None or eq <= 0 or any(not leg.mid(s) for s in held):
            return None
        gross = leg.gross(held)
        mms = []
        for s in held:
            ld = leg.exchange.liq_distance_pct(s)
            if ld is not None and ld < 50.0:
                mms.append(max(0.0, eq - ld / 100.0 * abs(leg.exchange.pos_units(s)) * leg.mid(s)))
        mm = max(mms) if mms else sum(abs(leg.exchange.pos_units(s)) * leg.mid(s) * leg.mmr.get(s, 0.012)
                                      for s in held)
        return max(0.0, (eq - mm) / gross * 100.0) if gross > 0 else None

    def free_pct(self, leg: Leg) -> float | None:
        """Free margin at the bot's own leverage: (equity - gross / leverage) / equity, %."""
        eq = leg.equity()
        if eq is None or eq <= 0:
            return None
        return (eq - leg.gross(self.markets) / self.lev[leg.name]) / eq * 100.0

    def hedge_room_ok(self, sym: str, add_usd: float) -> str | None:
        eq = self.hl.equity()
        if eq is None or eq <= 0:
            return "no-equity"
        if (self.leg_gross(self.hl) + add_usd) / eq > self.hedge_lev_cap + 1e-9:
            return "leverage"
        ld = self.proj_liq_pct(self.hl, sym, add_usd)
        if ld is not None and ld < self.threshold_pct(sym) * self.d["deleverage"]["urgent_frac"]:
            return "liq-distance"         # refused: the legging guard unwinds the TxFlow fill instead
        return None

    def entry_blockers(self, sym: str, units: float) -> list[str]:
        out = []
        if not self.venue_up(self.tx):
            out.append("txflow-down")
        if not self.venue_up(self.hl):
            out.append("hedge-down")
        if getattr(self.tx.exchange, "fatal", None) or getattr(self.hl.exchange, "fatal", None):
            out.append("reduce-only")          # 13 Dec audit, live-1: an account answered 52002 (it stays up)
        if self.clock() < self.cooldown_until:
            out.append("legging-cooldown")
        if self.exit_all or self.urgent_flatten or self.flattening or self._closing:
            out.append("exiting")
        if self.hold_only:
            out.append("hold-only")
        if getattr(self.journal, "down", False):
            # 13 Dec audit, disk-1: the journal cannot write (a full disk): no new risk while orders and fills
            # cannot be recorded. Exits, hedges, trims and flatten go on; it clears itself once a write works
            out.append("journal-down")
        if self.fb.age(sym) > self.d["funding"]["stale_s"]:
            out.append("funding-stale")
        if not self.basis.warm(sym):
            out.append("basis-cold")
        else:
            out += self.basis_blockers(sym, units)
        if self.naked_usd(sym) > self.tol(sym):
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
            if eq is None or eq <= 0 or gross / eq > self.lev[HEDGE] + 1e-9:
                out.append("hedge-leverage")
            # neither leg may end up closer to liquidation than T x entry_headroom (margin does not net across
            # the venues, so each leg is projected on its own)
            floor = self.threshold_pct(sym) * self.d["deleverage"]["entry_headroom"]
            for leg in (self.tx, self.hl):
                ld = self.proj_liq_pct(leg, sym, abs(units) * (leg.mid(sym) or mid))
                if ld is None or ld < floor:
                    out.append("liq-headroom")
                    break
        # 13 Dec audit 6, noted-7: a HELD market whose book has no mid (one side empty) counts $0 in its leg's gross,
        # so the leverage and headroom checks above read that leg too light. No new risk on any market while it lasts
        # (fail closed); hard, as those checks are, so a resting entry is cancelled too. A one-sided book of a market
        # not held blocks nothing (jrnl-1); exits, hedges, trims, deleverage and flatten do not read this
        if any(leg.exchange.pos_units(s) and not leg.mid(s) for leg in (self.tx, self.hl) for s in self.markets):
            out.append("held-no-mark")
        if self.delever:
            out.append("delever")
        if self.vg_reasons(sym):                         # the shared guard blocks new risk (exits are untouched)
            out.append("volguard")
        adv = self.advice()
        if adv is not None:                              # ahead of an event: no new risk above lev x leverage_scale
            for leg in (self.tx, self.hl):
                eq, m = leg.equity(), leg.mid(sym) or mid
                if not eq or eq <= 0 or not m or \
                        (leg.gross(self.markets) + abs(units) * m) / eq > self.lev[leg.name] * adv.leverage_scale:
                    out.append("event-leverage")
                    break
        return out

    def basis_blockers(self, sym: str, units: float) -> list[str]:
        """The basis check for a TxFlow order of `units` (signed: + buys). Band rule (entry.basis_k null): the basis
        within basis_band_bps of its mean. Timing (basis_k = k): at least k rolling std in the order's favour (a buy
        when TxFlow is cheap vs its mean: dev <= -k sd), never further than 3 x the band (a stale book is not an
        edge), and after basis_max_wait_min of waiting the band rule again, so timing can delay an order but never
        hold it back for long."""
        e = self.d["entry"]
        dev = self.basis.dev(sym)
        if dev is None:
            return ["basis-off"]
        k = e.get("basis_k")
        if k is None:
            return ["basis-off"] if abs(dev) > e["basis_band_bps"] else []
        if abs(dev) > 3 * e["basis_band_bps"]:
            return ["basis-off"]
        now = self.clock()
        key = (sym, sgn(units))
        sd = self.basis.sd(sym) or 0.0
        if sgn(units) * dev <= -float(k) * sd:
            self._basis_wait.pop(key, None)
            return []
        since = self._basis_wait.setdefault(key, now)
        if now - since >= float(e["basis_max_wait_min"]) * 60 and abs(dev) <= e["basis_band_bps"]:
            return []
        return ["basis-wait"]

    def exit_blockers(self, sym: str) -> list[str]:
        out = []
        if not self.venue_up(self.tx):
            out.append("txflow-down")
        if not self.venue_up(self.hl):
            out.append("hedge-down")
        if self.naked_usd(sym) > self.tol(sym):
            out.append("naked-leg")
        if self.hedge_busy(sym):
            out.append("hedge-in-flight")
        if self.tx_unsettled(sym):
            out.append("txflow-unsettled")
        if self.hl.book(sym).mid is None:
            # 13 Dec audit 5, csafe-2: a one-sided hedge book no longer takes the venue down ("hedge-down" above), but
            # the hedge of an exit's fill needs both sides. Hard, so a resting exit is cancelled as under "hedge-down".
            # Not book_problems: a quiet weekend stock book reads stale and would hold every exit with no end
            out.append("hedge-no-book")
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
            if f.mid:
                self._fill_mid[f.symbol] = (f.mid, now)   # the legging guard's reference in taker mode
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
        self._true_up_pieces(f.symbol)
        self.journal.write("fill", leg=leg.name, sym=f.symbol, side="sell" if f.is_ask else "buy", px=f.price,
                           sz=f.size, fee=round(f.fee_usd, 6), maker=f.maker, cid=f.cid,
                           pos=leg.exchange.pos_units(f.symbol))
        self._paper_dirty = True                         # paper.resume: tick() saves the accounts within seconds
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
        touch = None if f.maker else self.hedge_touch.get(f.cid)   # IOC fills only (a maker fill has no slip)
        slip = None
        if touch:
            slip = (touch - f.price) / touch * 1e4 if f.is_ask else (f.price - touch) / touch * 1e4
        hl_fee = f.fee_usd * (notional / (f.price * f.size)) if f.size else 0.0
        self.tuner.observe(Sample(now, f.symbol, notional, tx_fee + hl_fee + cost, now - first_t, slip,
                                  sum(waits) / len(waits) if waits else None, arm))

    def _true_up_pieces(self, sym: str) -> None:
        """12 Dec audit 2, exits-5: the pieces are the primary fills still waiting for their hedge, so together they can
        never be more than the true net (primary + hedge positions, both already updated for this fill). A fill that
        moves the net without matching a piece (a flatten closing the hedge leg first, then the primary's closing sell)
        left a "phantom" piece for good: its old price skewed the legging guard's reference and the next hedge booked
        legging cost against it. Pieces of the other sign than the net (all of them when the net is under half a
        primary step) are dropped, and the OLDEST of the net's sign are trimmed until they total at most |net| (hedges
        match the oldest first, so the newest are the ones still unhedged). Only ever trims: a piece the true net still
        backs stays, so a real naked net keeps its reference at once."""
        q = self.pieces.get(sym)
        if not q:
            return
        net = self.tx.exchange.pos_units(sym) + self.hl.exchange.pos_units(sym)
        s = sgn(net) if abs(net) > self.tx.specs[sym].step / 2 else 0
        keep = [p for p in q if s and sgn(p.units) == s]
        excess = sum(abs(p.units) for p in keep) - abs(net)
        if len(keep) == len(q) and excess <= 1e-12:
            return                                       # the usual case: nothing to change
        while keep and excess > 1e-12:
            head = keep[0]
            take = min(abs(head.units), excess)
            head.fee -= head.fee * (take / abs(head.units))   # pro rata, as _add_piece nets them
            head.units -= sgn(head.units) * take
            excess -= take
            if abs(head.units) < 1e-12:
                keep.pop(0)
        q.clear()
        q.extend(keep)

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

    def on_tape_hedge(self, sym: str, trades: list) -> None:
        """The same check on the hedge venue's tape (Lighter: account indexes). The two legs trade on separate
        venues, so they can never trade with each other; each venue is checked on its own."""
        if not self.hedge_account:
            return
        for t in trades:
            a, b = str(getattr(t, "ask_account", "")), str(getattr(t, "bid_account", ""))
            if a == b == self.hedge_account:
                log.critical("SELF-TRADE on the hedge venue %s (trade %s): pausing", sym, getattr(t, "trade_id", "?"))
                self.journal.write("self_trade", leg=HEDGE, sym=sym, trade=getattr(t, "trade_id", None),
                                   px=getattr(t, "price", None), sz=getattr(t, "size", None))
                self.pair_risk.paused = "self-trade seen on the hedge venue: investigate, then `resume`"
                self.save_state()

    # ------------------------------------------------------------------ order plumbing
    def _veto_note(self, leg: Leg, op: Op, v: Veto) -> None:
        key = f"{leg.name}:{getattr(op, 'symbol', '')}:{v.reason}"
        now = self.clock()
        self._refused[(leg.name, getattr(op, "symbol", ""), getattr(op, "tag", None))] = (v.reason, now)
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

    async def send(self, leg: Leg, ops: list[Op], why: str | None = None,
                   urgent: bool | None = None) -> list[OpResult | None]:
        """Approve each op (vetoes are logged and skipped), submit the approved ones in one batch.
        Returns one result per op (None = vetoed, or no request budget). Places and modifies of one market on one
        leg are sent one batch at a time, so a second order is approved only after the first is on the adapter's
        books (the gate can then see it for self-cross; audit 2). Once the bot is closing, only cancels, hedges and
        unwinds go. `why` is journalled with every order: each trade carries its carry/rebalance/risk reason."""
        syms = sorted({op.symbol for op in ops if isinstance(op, (Place, Modify))})
        locks = [self._lock_for(leg, s) for s in syms]
        for lk in locks:
            await lk.acquire()
        try:
            return await self._send_locked(leg, ops, why, urgent)
        finally:
            for lk in reversed(locks):
                lk.release()

    async def _budget_ok(self, leg: Leg, approved: list, urgent: bool | None = None) -> bool:
        """Lighter Standard: 60 requests a minute for everything on the account. Urgent sends (IOCs, cancels) may
        use the last dn.hedge_limits.reserve of it and wait up to 2 s; everything else leaves the reserve alone
        and simply waits for a later tick."""
        lim = leg.limiter
        if lim is None:
            return True
        hl = self.d["hedge_limits"]
        n = len(approved) if hl["count"] == "tx" else 1
        if urgent is None:
            urgent = any(isinstance(a.op, (Cancel, CancelAll)) or getattr(a.op, "tif", None) == "ioc"
                         for a in approved)
        if lim.try_acquire(n, 0 if urgent else int(hl["reserve"])):
            return True
        if urgent and await lim.acquire(n, 0, max_wait=1.0):    # < the adapter's 2 s approval age
            return True
        now = self.clock()
        if now - self._budget_skip_said > 30:
            self._budget_skip_said = now
            log.warning("%s request budget: %d/%d used in the last minute; %s send deferred", leg.name, lim.used(),
                        lim.limit, "an URGENT" if urgent else "a routine")
            self.journal.write("budget_wait", leg=leg.name, used=lim.used(), urgent=urgent)
        return False

    def cross_account(self, leg: Leg, op: Op) -> list[LiveOrder]:
        """Two accounts on ONE order book (dn_config.same_book): the other leg's live orders that this order could
        match. A buy matches the other account's asks at or under its price, a sell its bids at or above it; an
        order still pending, cancelling or in flight as an IOC counts, at every price the venue may still hold it
        at. The legs must never trade with each other, so such an order is refused (never sent) until those
        orders are gone. Other pairs rest on two separate books and can never match: always empty."""
        if not self.same_book or not isinstance(op, (Place, Modify)):
            return []
        is_ask = op.is_ask
        if isinstance(op, Modify):
            mine = leg.exchange.order(op.cid)
            if mine is not None:
                is_ask = mine.is_ask
        other = self.hl if leg is self.tx else self.tx
        hit = []
        for o in other.exchange.live_orders():
            if o.symbol != op.symbol or o.is_ask == is_ask:
                continue
            prices = [o.price] + ([o.alt[0]] if o.alt else [])
            if any(op.price <= p + 1e-12 if is_ask else op.price >= p - 1e-12 for p in prices):
                hit.append(o)
        return hit

    async def _send_locked(self, leg: Leg, ops: list[Op], why: str | None = None,
                           urgent: bool | None = None) -> list[OpResult | None]:
        approved, idx = [], []
        for i, op in enumerate(ops):
            if self._closing and isinstance(op, (Place, Modify)) and getattr(op, "tag", None) not in ("hedge", "unwind"):
                continue
            hit = self.cross_account(leg, op)
            if hit:
                self.cross_vetoes += 1
                self._veto_note(leg, op, Veto("cross-account"))
                # a hedge or an unwind removes pair risk and must get through: clear the other account's orders in
                # its way (it is sent on a later tick, once they are gone). Anything else simply waits
                if getattr(op, "tag", None) in ("hedge", "unwind") or getattr(op, "tif", None) == "ioc":
                    other = self.hl if leg is self.tx else self.tx
                    gone = [Cancel(o.symbol, o.cid) for o in hit if o.status != "cancelling" and o.tif != "ioc"]
                    if gone:
                        self.journal.write("cross_account_clear", leg=leg.name, sym=op.symbol,
                                           tag=getattr(op, "tag", None), cancelled=[c.cid for c in gone])
                        await self.send(other, gone, why="cross-account: the other leg must trade here", urgent=True)
                continue
            try:
                approved.append(leg.risk.approve(op, approved))
                idx.append(i)
            except Veto as v:
                self._veto_note(leg, op, v)
        out: list[OpResult | None] = [None] * len(ops)
        if not approved:
            return out
        if not await self._budget_ok(leg, approved, urgent):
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
            was = leg.risk.rate_halt
            leg.risk.note_rate_breach(n)
            if leg.risk.rate_halt and not was:
                self.save_state()                         # 13 Dec audit, crash-1: kept from the moment it is set
            if leg.limiter is not None:
                leg.limiter.note_breach()                 # the venue said 429: back off the whole budget
        for i, r in zip(idx, rep.results):
            out[i] = r
            op = ops[i]
            if isinstance(op, (Place, Modify)):
                self.journal.write("order", leg=leg.name, op=type(op).__name__, sym=op.symbol,
                                   tag=getattr(op, "tag", None), side="sell" if op.is_ask else "buy",
                                   px=op.price, sz=op.size, cid=op.cid, ok=r.ok, detail=r.detail,
                                   reduce_only=getattr(op, "reduce_only", None), tif=getattr(op, "tif", None),
                                   why=why or self.why.get(op.symbol) or None)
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
        while time.monotonic() < deadline:
            try:
                await asyncio.wait_for(self.safety_tick(), max(0.5, deadline - time.monotonic()))
            except asyncio.TimeoutError:
                break
            if not self.tx.exchange.live_orders() and all(self.naked_usd(s) <= self.tol(s) for s in self.markets):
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
        prev_beat = self.beat["main"]
        self.beat["main"] = self.mono()
        lag = self.beat["main"] - self.beat["safety"]
        if lag > 3.0:
            # PAPER: this loop was silent for as long as the safety loop, so the whole process stood still: the
            # computer slept (a closed lid; on Windows the monotonic clock counts the sleep). That is no stuck
            # safety loop, and a restart would be worse than none: paper accounts live in this process (8 Dec: two
            # lid closes, two restarts, each from the opening balances). The safety loop gets 10 s to tick again;
            # until it does nothing is placed, and if it does not the stall rule below still stops the bot.
            # Testnet and live keep the restart: there it re-reads the venues, which is what a real account needs
            frozen = self.beat["main"] - prev_beat
            if self.mode == "paper" and frozen > 60.0 and lag - frozen < 3.0:
                self._frozen_until = self.beat["main"] + 10.0
                log.warning("the process stood still for %.0f s (the computer slept?): the paper run goes on", frozen)
                self.journal.write("frozen", s=round(frozen))
                # what still rests was priced before the sleep: take it off before the books come back
                return not await self._stage("frozen-cancel", self.cancel_all, "the process stood still")
            # the safety loop (hedges, STOP) is stuck: place nothing; after 60 s stop for a restart (audit-2 N6)
            if lag > 60.0 and not self._stop_req and self.beat["main"] >= self._frozen_until:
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
        ok &= await self._stage("activity", self._activity, now)
        ok &= await self._stage("settle", self._settle, now)   # before the plan: it trades the direction of this hour
        ok &= await self._stage("trade", self._trade, now)
        ok &= await self._stage("tuning", self._tune, now)
        ok &= await self._stage("accrue", self._accrue, now)
        # 13 Dec audit, disk-5: these cadences are wall-clock differences; after a backward step they are due at once
        # (they stood still for as long as the step: no status line, no ledger record, no paper save)
        if due(now, self._last_status, 30):
            self._last_status = now
            log.info(self.status_line())
        eq = self.trusted_equity()
        if eq is not None:
            if self.ledger.start_equity is None:
                self.ledger.start_equity = eq
            self.ledger.pnl_usd = eq - self.ledger.start_equity
        if due(now, self._last_ledger_write, 300):
            self._last_ledger_write = now
            self.journal.write("ledger", **self.ledger.as_dict())
            self.save_state()                            # the epoch ledger survives restarts (N9)
        elif ((self._paper_dirty and due(now, self._paper_saved, 2.0))
              or (self.paper_resume and due(now, self._paper_saved, 60.0))):
            # a fill or a funding payment: at most 2 s can be lost, in every mode (13 Dec audit, crash-3: the ledger is
            # restored in every mode, and a testnet/live crash lost up to 5 minutes of its fills, fees and funding).
            # paper.resume also once a minute, so that a restart knows to the minute how long the bot was down and the
            # ledger's hours lose a minute at most (11 Dec: stopped for 33 s, "CONTINUES after 269 s down" was the age
            # of a file saved every 5 minutes)
            self.save_state()
        self._last_tick = now
        return not ok

    def _advance(self, now: float) -> None:
        for leg in (self.tx, self.hl):
            adv = getattr(leg.exchange, "advance", None)
            if adv is not None:
                adv(now)
        if self._paper_transit:
            self._paper_arrivals(now)

    def trusted_equity(self) -> float | None:
        """Pair equity, or None while any held market lacks a fresh, sane book on either leg: during a feed
        reconnect a missing mark drops one leg's unrealized P&L and a hedged pair reads as a loss (paper, 26 Oct:
        four false $10-21 loss halts, each in the minute TxFlow's feed reconnected)."""
        stale = self.d["outage"]["book_stale_s"]
        now = self.clock()
        for leg in (self.tx, self.hl):
            if not self.venue_up(leg):
                return None
            for s in self.markets:
                if not leg.exchange.pos_units(s):
                    continue
                bk = leg.book(s)
                if not bk.ready or bk.mid is None or bk.crossed or now - bk.updated > stale:
                    return None
        return self.pair_equity()

    def _day(self, now: float) -> None:
        self._sync_halts()
        eq = trusted = self.trusted_equity()
        pr = self.pair_risk
        pending = (self._loss_seen, self._loss_carry)
        if self._loss_restored is not None and trusted is not None:
            # 13 Dec, O1: a loss check that waited at the restart, judged on the first trusted equity. The same UTC
            # day needs nothing more: the first trusted equity of a process is judged at once by tick_day below,
            # against the day's start it loads then (the halt comes no later than seen + loss_confirm_s; still past
            # the limit or not, as now). A day that has ended since: the old day's loss is judged as clock-5 judges
            # one still waiting at 00:00 UTC, against that day's start (the new day starts at the equity now, which
            # forgot it). Still past the old limit on this equity: the halt at seen + loss_confirm_s, or at once
            # when that is over; recovered: dropped. Its `until` is the end of seen's UTC day + loss_confirm_s, as
            # clock-5 sets it in a process left running (its first tick after 00:00 UTC + loss_confirm_s): seen +
            # loss_confirm_s was earlier, and one tick without a trusted equity in between dropped the halt (review)
            seen, day, ref = self._loss_restored
            self._loss_restored = None
            if day != pr.utc_day() and self._loss_carry is None:
                self._loss_carry = (seen, ref, (seen // 86400 + 1) * 86400 + float(self.d["loss_confirm_s"]))
                self._carry_restored = True
        if self._loss_seen is not None and not pr.loss_halt and pr.start_equity is not None and \
                pr.day_key is not None and pr.day_key != pr.utc_day():
            # 12 Dec audit 2, clock-5: UTC midnight came while a loss past the limit waited for loss_confirm_s.
            # The new day starts as before; the old day's loss is still judged against the old day's start
            self._loss_carry = (self._loss_seen, pr.start_equity, now + float(self.d["loss_confirm_s"]))
        if eq is not None and pr.start_equity is not None and pr.day_key == pr.utc_day() and \
                eq - pr.start_equity <= -float(pr.p["daily_loss_usd"]):
            # a real pair loss persists; a mark glitch does not: the halt waits dn.loss_confirm_s
            self._loss_seen = self._loss_seen or now
            if self._loss_seen > now:
                # 13 Dec audit 6, noted-1: the clock stepped back past it, and the wait stood still for the step: it
                # restarts now. Kept on the wall clock (it is saved, and the day roll is judged from it)
                self._loss_seen = now
            if now - self._loss_seen < float(self.d["loss_confirm_s"]):
                eq = None
        else:
            self._loss_seen = None
        pr.tick_day(eq)
        if self._loss_carry is not None:
            self._carried_loss(now, trusted)
        if (self._loss_seen, self._loss_carry) != pending:
            self.save_state()                            # O1: a restart inside the wait must not forget it
        self._sync_halts()
        if self.pair_risk.loss_halt and not self._was_loss_halted:
            # the day is over for this bot: after the flatten it stays flat until a human says `resume` (audit L4)
            self.exit_all = True
            if self.cfg["risk"].get("flatten_on_loss_halt", True):
                # 13 Dec audit 6, noted-5: `flattening` read only loss_halt, which the day roll clears: a halt just
                # before 00:00 UTC lost its IOC flatten there with positions open. Its own flag, saved, cleared by
                # `resume` only, as the halt carried over midnight has (_carried_loss)
                self.loss_flatten = True
            self.save_state()
            log.error("pair loss halt: %s; positions %s, then flat until `resume`", self.pair_risk.loss_halt,
                      "flattened" if self.cfg["risk"].get("flatten_on_loss_halt", True) else "held")
        self._was_loss_halted = bool(self.pair_risk.loss_halt)

    def _carried_loss(self, now: float, eq: float | None) -> None:
        """12 Dec audit 2, clock-5: a loss past the limit seen before UTC midnight and not yet confirmed. Still past
        the old day's limit once it has held loss_confirm_s: the old day's halt (flat until `resume`; the halt
        itself is the old day's and is not carried into the new one). Recovered first: a mark glitch, dropped.
        No trusted equity until loss_confirm_s after midnight: dropped, as the same-day wait drops it."""
        seen, ref, until = self._loss_carry
        if seen > now:
            # 13 Dec audit 6, noted-1: a backward clock step past `seen` held the confirm wait for the step: both waits
            # restart now, the wait for a trusted equity no shorter than it was (_day saves the change)
            seen, until = now, now + (until - seen)
            self._loss_carry = (seen, ref, until)
        limit = float(self.pair_risk.p["daily_loss_usd"])
        if eq is not None:
            self._carry_restored = False                 # O1: judged on a trusted equity from here on, as any carry
        if eq is not None and eq - ref > -limit:
            self._loss_carry = None
        elif eq is not None and now - seen >= float(self.d["loss_confirm_s"]):
            self._loss_carry = None
            log.error("pair loss halt (the day before): daily loss %.2f USD <= -%.2f held over 00:00 UTC; flat until "
                      "`resume`", eq - ref, limit)
            pr = self.pair_risk
            # 12 Dec audit 2 review, clock-5: exit as a same-day halt does. With risk.flatten_on_loss_halt (default
            # true) that is the reduce-only IOC flatten, not exit_all's post-only maker exit. The new day's loss_halt
            # stays unset (the halt is the old day's), so the flatten rides on a pause + flatten, which the state
            # file keeps and `resume` clears, as the console `flatten` does. Off: the halt would have held the pair
            # until 00:00 UTC and then exited through exit_all, which is what exit_all alone does now
            flat_on = bool(self.cfg["risk"].get("flatten_on_loss_halt", True))
            flat = flat_on and not pr.flatten
            if flat:
                pr.paused = pr.paused or (f"pair loss halt (the day before): daily loss {eq - ref:.2f} USD <= "
                                          f"-{limit:.2f} held over 00:00 UTC: positions flattened; `resume` when checked")
                pr.flatten = True
                self._sync_halts()
            # 12 Dec audit 3, console-1: pr.flatten alone was undone by a console `kill`, which stopped the flatten
            # (a same-day halt keeps flattening: `flattening` reads loss_halt). Its own flag, saved, cleared by
            # `resume` only, keeps this halt flattening as a same-day one does
            newly = flat_on and not self.loss_flatten
            if flat_on:
                self.loss_flatten = True
            if not self.exit_all or flat or newly:
                self.exit_all = True
                self.save_state()
        elif now > until and not self._carry_restored:
            # 13 Dec, O1: one read back at a restart waits for the first trusted equity instead (the feeds of the new
            # process take up to a few minutes, longer than the wait); never a halt on its own
            self._loss_carry = None

    def _guards(self, now: float) -> None:
        if self.vg is not None and now - self._calendar_said >= 86400:
            self._calendar_said = now
            try:
                if self.vg.next_event(now) is None:
                    log.warning("volatility guard: no scheduled event left in data/events.yaml: pre-event advice "
                                "is off until the calendar is extended")
                elif self.vg.kinds_run_out(now):
                    log.warning("volatility guard: no %s left in data/events.yaml: no pre-event advice for those "
                                "until the calendar is extended", self.vg.run_out_text(now))
            except Exception:  # noqa: BLE001
                pass
        self._delever_guard(now)
        self._collateral_guard(now)
        self._outage_guard(now)

    def _set_hold_only(self, reason: str, until: float) -> None:
        if self.hold_only and self.hold_only.get("reason") == reason:
            return
        # 13 Dec audit 6, noted-6: "since" tells a turn's exit made before hold-only from one made under it (_plan).
        # A new reason keeps the first start; one saved before this has none (0: no turn is taken as made before it)
        since = float(self.hold_only.get("since", 0.0)) if self.hold_only else self.clock()
        self.hold_only = {"reason": reason, "until": until, "since": since}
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
        for s in list(self._one_sided_since):            # csafe-3 review: a whole hedge book ends that market's wait
            hb = self.hl.book(s)
            if hb.best_bid is not None and hb.best_ask is not None:
                del self._one_sided_since[s]
        self.flattening = (self.urgent_flatten or (pr.paused is not None and pr.flatten) or self.loss_flatten or
                           (bool(pr.loss_halt) and bool(self.cfg["risk"].get("flatten_on_loss_halt", True))))
        if self.flattening:
            await self._flatten_step()
        elif self.delever and self.delever["urgent"] and not (self.venue_up(self.tx) and self.venue_up(self.hl)):
            # never trim one leg alone: with a venue down, the trim would leave the other leg naked (audit 5, L1)
            if now - self._down_trim_said >= 60:
                self._down_trim_said = now
                log.critical("DELEVERAGE needs taker trims but %s is down: waiting (the outage guard and STOP "
                             "are the tools now)", "txflow" if not self.venue_up(self.tx) else "the hedge venue")
        elif self.delever and self.delever["urgent"]:
            # the distance kept shrinking: trim TxFlow with reduce-only IOCs; the hedges follow as IOCs too
            await self._cancel_work("delever")              # our own resting bid/ask would block the IOC (self-cross)
            for s in self.markets:
                pos, plan = self.tx.exchange.pos_units(s), self.plans[s].units
                # a plan on the other side (a turn the trim left alone: 12 Dec audit, risk-1) keeps none of the old side
                u, goal = abs(pos), abs(plan) if sgn(plan) == sgn(pos) else 0.0
                if u <= goal + self.tx.specs[s].step:
                    continue
                hb = self.hl.book(s)
                if hb.best_bid is None or hb.best_ask is None:
                    # 13 Dec audit 5, csafe-3: since a one-sided book no longer takes its venue down, the wait above
                    # misses it; the hedge IOC needs both sides (_hedge), so a primary trim here would leave the hedge
                    # leg naked until the book is whole again. The other markets still trim.
                    # Review D: but not with no end. Under the old rule the outage guard flattened this leg after
                    # outage.flatten_after_min; the venue now stays up, so after that long the trim goes out anyway
                    # (the primary near liquidation is the bigger risk; the hedge follows once its book is whole)
                    lim = self.d["outage"]["flatten_after_min"] * 60.0
                    if self._one_sided_since.get(s, now) > now:
                        # 13 Dec audit 6, noted-4: a backward clock step past the wait's start added the step to it:
                        # the wait restarts now (conservative for the hedge)
                        self._one_sided_since[s] = now
                    waited = now - self._one_sided_since.setdefault(s, now)
                    said = now - self._one_sided_trim_said.get(s, -math.inf) >= 60
                    if said:
                        self._one_sided_trim_said[s] = now
                    if lim <= 0 or waited < lim:
                        if said:   # 13 Dec audit 6, rev2-2: 0 or less means no bound, not "x of 0 min"
                            log.critical("DELEVERAGE needs a taker trim of %s but the hedge venue's %s book is "
                                         "one-sided: that market waits (%s; the other markets trim)", s, s,
                                         f"{waited / 60:.0f} of {lim / 60:.0f} min" if lim > 0 else
                                         f"{waited / 60:.0f} min so far, no bound set: outage.flatten_after_min "
                                         f"{self.d['outage']['flatten_after_min']:g}")
                        continue
                    # 13 Dec audit 6, rev2-2: the bound is there for a PRIMARY near liquidation. When the deleverage
                    # is the hedge leg's, a primary cut helps no leg (the hedge cannot trade on that book) and leaves
                    # the hedge's excess naked: wait on. The primary is judged as _delever_guard judges it: each held
                    # market's own distance, or the account's joint one when nearer (cross margin)
                    joint = self.leg_liq_pct(self.tx)
                    near = None                                  # (distance / T, distance, T) of the nearest market
                    for m in self.markets:
                        ld = self.tx.exchange.liq_distance_pct(m) if self.tx.exchange.pos_units(m) else None
                        if ld is not None:
                            ld = min(ld, joint) if joint is not None else ld
                            t = self.threshold_pct(m)
                            if near is None or ld / t < near[0]:
                                near = (ld / t, ld, t)
                    if near is None or near[0] >= 1.0:
                        if said:
                            log.critical("DELEVERAGE needs a taker trim of %s but the hedge venue's %s book has been "
                                         "one-sided for %.0f min (past the bound): the primary is not the leg at risk "
                                         "(it reads %s, T %s), so a cut would only leave the hedge naked; that "
                                         "market waits (the other markets trim)", s, s, waited / 60,
                                         "-" if near is None else f"{near[1]:.1f}%",
                                         "-" if near is None else f"{near[2]:.1f}%")
                        continue
                    if said:
                        log.critical("DELEVERAGE: the hedge venue's %s book has been one-sided for %.0f min: trimming "
                                     "the primary anyway; the hedge follows once that book is whole", s, waited / 60)
                await self._unwind(self.tx, s, u - goal)
        elif halted is not None:
            await self._cancel_work(f"halted: {halted[0]}")
            await self._trim_off_grid()
        else:
            if due(now, self.last_plan, self.d["plan_every_s"]):   # 13 Dec audit 6, noted-3: a backward step too
                self._plan(now)
            for s in self.markets:
                if pr.halted() is not None:
                    break      # 13 Dec audit, race-4: a console kill/flatten landed during this tick's order call
                await self._execute(s, now)

    async def _trim_off_grid(self) -> None:
        """12 Dec audit 3, console-4: a halt (`kill`, a rate halt, ...) cancels the entry whatever its fill state, and
        a partly filled entry on a market whose hedge step is coarser leaves the primary off the pair grid: the hedge
        can match only the grid floor, so the pair is underhedged for the whole pause (_execute keeps such a remainder,
        the halted branch did not). The off-grid part is trimmed with a reduce-only IOC, down to the floor the hedge
        matches, never below it, and never a new entry. Not under STOP (it sends nothing but cancels), not while our
        entry's cancel is still on its way, and not when the part is under the smallest order _unwind sends (it would
        round that up and cut below the floor).

        13 Dec, O4: nor under a rate halt (the primary's or the pair's: that halt is there to send nothing; the gate
        lets a reduce-only IOC through it), nor while the primary venue is down or this market's primary book is
        missing, stale or crossed (an order cannot be judged on it; _unwind's own venue check still counted a try
        and the back-off grew to 30 s, so the trim came late once the venue was back). Such a wait counts no try:
        the trim runs on the first tick after the rate halt or the outage ends, while the pause is still on."""
        h = self.tx.risk.halted()
        if h is not None and not h[1]:
            return                                       # STOP file: nothing but cancels
        blocked = bool(self.tx.risk.rate_halt or self.pair_risk.rate_halt) or not self.venue_up(self.tx)
        now = self.clock()
        for s in self.markets:
            pos = self.tx.exchange.pos_units(s)
            if not pos or self.on_pair_grid(s, pos):
                self._trim_wait.pop(s, None)             # flat or on the grid: nothing waits
                continue
            if blocked or {"book-not-ready", "book-stale", "book-crossed"} & set(self.book_problems(self.tx, s)):
                self._trim_wait.pop(s, None)             # O4: no try made; the next one is not held back
                continue
            if self.work[s] is not None or self.tx_unsettled(s):
                continue
            hp = self.hl.exchange.pos_units(s)
            if hp and (hp > 0) == (pos > 0):
                continue                                 # both legs on one side: not a hedged pair, not this trim's case
            g = self.pair_step(s)
            sp = self.tx.specs[s]
            off = sp.floor_sz(abs(pos) - math.floor(abs(pos) / g + 1e-6) * g)
            # 12 Dec check of audit 3, ops-1 and ops-2: only the part the hedge does not cover. A partly filled EXIT
            # leaves the hedge larger than the primary; trimming the primary there made the net larger (and with the
            # hedge venue down, left a whole hedge step naked). A trim never grows the net, whichever venue is down
            off = min(off, sp.floor_sz(max(abs(pos) - abs(hp), 0.0) + 1e-9))
            mid = self.tx.mid(s) or 0.0
            if off <= 0 or not mid or off * mid < self.min_usd(self.tx, s, mid) * 1.02:
                continue
            # ops-3: an IOC that cannot fill (a book wider than the unwind's slippage cap) was sent again on every
            # tick of the pause, about 120 a minute against the venue's rate budget. Same position as at the last
            # trim: wait 2 s, 4 s ... 30 s before the next
            last = self._trim_wait.get(s)
            same = last is not None and abs(last[0] - pos) < sp.step / 2
            # (13 Dec audit 6, noted-4: a wait beyond its 30 s cap is a backward clock step, not a back-off: due)
            if same and now < last[2] <= now + 30.0:
                continue
            n = min(last[1] + 1, 4) if same else 0
            self._trim_wait[s] = (pos, n, now + min(30.0, 2.0 * 2 ** n))
            await self._unwind(self.tx, s, off, why="halted: trim to the pair grid (the hedge's step)")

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
                if u and abs(u) * (leg.mid(s) or 0.0) < self.venue_min_usd(leg, s) * 0.999:
                    continue                             # dust: no venue would take it (audit 6, N3)
                if u and self.venue_up(leg) and not (leg is self.hl and self.hedge_busy(s)):
                    await self._unwind(leg, s, abs(u), why="risk: flatten (" + (self.pair_risk.paused or "loss halt or outage") + ")")

    def _tune(self, now: float) -> None:
        dt_h = max(0.0, min(now - self._last_tick, 60.0)) / 3600.0
        for s in self.markets:
            self.tuner.observe_held(s, abs(self.tx.exchange.pos_units(s)) * (self.tx.mid(s) or 0.0), dt_h)
        for name in self.tuner.step():
            self.journal.write("tuned", knob=name)

    async def _stuck_cancels(self, now: float) -> None:
        """Re-send cancels whose first try did not land, on both legs (audit H1). The adapter decides which
        (stuck_cancels), and they come back already approved by the gate; Lighter counts them in its budget."""
        for leg in (self.tx, self.hl):
            fn = getattr(leg.exchange, "stuck_cancels", None)
            pending = sum(1 for o in leg.exchange.live_orders() if o.status == "cancelling")
            if fn is None or (leg.limiter is not None and leg.limiter.available(0) < max(1, pending)):
                continue                                 # not enough budget for all of them: ask next tick
            ops = fn(now)
            if ops and await self._budget_ok(leg, ops, urgent=True):
                log.warning("re-sending %d stuck %s cancel(s)", len(ops), leg.name)
                rep = await leg.exchange.submit(ops)
                if rep.rate_limited:
                    leg.breaches.append(self.clock())
                    was = leg.risk.rate_halt
                    leg.risk.note_rate_breach(sum(1 for t in leg.breaches if self.clock() - t < 600))
                    if leg.risk.rate_halt and not was:
                        self.save_state()                 # crash-1: as in send()
                    if leg.limiter is not None:
                        leg.limiter.note_breach()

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
        self.loss_flatten = False                        # 12 Dec audit 3, console-1: only `resume` clears it
        self._trim_wait.clear()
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
            self.pair_risk.paused = self.pair_risk.paused or "STOP file was present: `resume` when ready"
            self.save_state()                            # a restart (STOP file gone) must stay paused (audit-4 L4)
        if any(o.status != "cancelling" for l in (self.tx, self.hl) for o in l.exchange.live_orders()):
            await self.cancel_all("STOP file")
        await self._stuck_cancels(self.clock())          # a cancel lost to a 429 or an error is re-sent (audit 6, N2)
        open_pos = {s: (self.tx.exchange.pos_units(s), self.hl.exchange.pos_units(s)) for s in self.markets
                    if self.tx.exchange.pos_units(s) or self.hl.exchange.pos_units(s)}
        now = self.clock()
        if due(now, self._last_status, 30):              # 13 Dec audit, disk-5: also after the clock stepped back
            self._last_status = now
            if open_pos:
                naked = {s: round(self.naked_usd(s), 2) for s in open_pos
                         if self.naked_usd(s) > self.tol(s)}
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
            # 13 Dec audit, jrnl-1: only a book with no nonce (none yet, or resyncing after a reconnect or a gap)
            # is a feed fault. A one-sided book in one market is that market's problem ('book-not-ready', the
            # None checks in _hedge and _unwind, trusted_equity's held-market check): taking the whole venue
            # down for it blocked every hedge there and, after flatten_after_min, flattened the other venue.
            stale = (not getattr(f, "connected", True) or now - getattr(f, "last_msg", now) > o["feed_silent_s"]
                     or any(leg.book(s).nonce is None for s in self.markets))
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
        j = self.journal                                 # 13 Dec audit, disk-1: say it, at most once a minute
        if getattr(j, "down", False):
            if self._journal_said is None or now - self._journal_said >= 60.0:
                self._journal_said = now
                log.error("journal cannot write (%s): %d lines lost; no new entries until it writes again "
                          "(exits, hedges and flatten go on). Free disk space", j.last_error, j.dropped)
        elif self._journal_said is not None:
            self._journal_said = None
            log.warning("journal writes again (%d lines lost in all): new entries allowed", j.dropped)
            j.write("journal_back", dropped=j.dropped)

    def _observe(self, now: float) -> None:
        depth = now - self._depth_at >= 10.0
        if depth:
            self._depth_at = now
        for s in self.markets:
            a, b = self.tx.mid(s), self.hl.mid(s)
            if a and b and self.venue_up(self.tx) and self.venue_up(self.hl):
                self.basis.observe(s, a, b)
            if a and self.venue_up(self.tx):
                self.moves.observe(s, a)
                if self.vg is not None:
                    try:
                        self.vg.observe(s, a, now)       # the guard's live filter (off by default) needs prices
                    except Exception:  # noqa: BLE001 - optional module
                        log.exception("volguard observe failed")
            if depth and b and self.venue_up(self.hl):
                self.depth.observe(s, self.hl.book(s))

    def _accrue(self, now: float) -> None:
        dt = max(0.0, min(now - self._last_tick, 60.0))
        self._roll_epoch(now)
        L = self.ledger
        h = dt / 3600.0
        oi = sum(abs(self.tx.exchange.pos_units(s)) * (self.tx.mid(s) or 0.0) for s in self.markets)
        L.oi_usd_h += oi * h
        L.hl_oi_usd_h += self.hl.gross(self.markets) * h
        L.tvl_usd_h += (self.tx.equity() or 0.0) * h
        L.hours += h
        if oi > 0:
            L.hours_in_market += h
        hour = int(now // 3600)
        if self._funding_hour is None:
            self._funding_hour = hour
        elif hour > self._funding_hour:
            first, self._funding_hour = self._funding_hour + 1, hour
            if self.settle_on:
                self._funding_due(first, hour, now)
            if not self.fund_settled:
                self._book_funding(hour - first + 1)
        if self._fund_owed:
            self._book_owed()                            # acct-3: hours a paper leg held while nothing ran

    # ------------------------------------------------------------------ settled funding and the hourly rule
    def note_settled(self, venue: str, sym: str, rows: dict[int, tuple[float, float]]) -> None:
        """dn_app: settled funding of one market on one exchange, {hour it was paid (epoch s): (percent per hour,
        USD per unit of position)}, both + when longs paid. The next tick books it, scores the hour and looks at
        the direction."""
        if sym not in self.plans or not rows:
            return
        book = self.settled.setdefault((venue, sym), {})
        new = {int(h): (float(r), float(v)) for h, (r, v) in rows.items() if int(h) not in book}
        if not new:
            return
        book.update(new)
        for h in sorted(book)[:-SETTLED_KEEP_H]:
            del book[h]
        self._gap_new.add(sym)

    def _funding_due(self, first: int, last: int, now: float) -> None:
        """A change of hour: note what each leg holds, to be booked and scored once both exchanges' settled
        funding for that hour is in. After the computer slept or a paper bot was down there are several at once:
        a paper account's positions stood still meanwhile, so each gets them (testnet and live: the last only)."""
        stale = float(self.d["funding"]["stale_s"])
        if self.mode != "paper":
            first = last
        for h in range(max(first, last - FUNDING_BACK_H + 1), last + 1):
            late = h < last or now - h * 3600.0 > 120.0   # passed while nothing ran: today's prices are not its
            m = {}
            for s in self.markets:
                u = [self.tx.exchange.pos_units(s), self.hl.exchange.pos_units(s)]
                if not any(u) and self.planner.boost_on and s not in self.planner.boost:
                    continue                             # nothing to book, and not a market the rule runs
                mids, rates = [None, None], [None, None]
                if not late:
                    for i, (leg, venue) in enumerate(((self.tx, TX), (self.hl, HEDGE))):
                        mids[i] = leg.mid(s)
                        r = self.fb.get(venue, s)
                        if r is not None and self.clock() - self.fb.rate[(venue, s)][1] <= stale:
                            rates[i] = r
                m[s] = {"u": u, "mid": mids, "r": rates}
            if m:
                self._fund_pending[h * 3600] = {"at": now, "m": m}
        self._paper_dirty = True

    def _settle(self, now: float) -> None:
        """Hours whose settled funding is in (or will not come: funding.settle_wait_s): book them, score them
        against the hourly rule, and let the direction follow."""
        if not self.settle_on:
            return
        wait = float(self.d["funding"]["settle_wait_s"])
        for ts in sorted(self._fund_pending):
            p = self._fund_pending[ts]
            for s in list(p["m"]):
                a = (self.settled.get((TX, s)) or {}).get(ts)
                b = (self.settled.get((HEDGE, s)) or {}).get(ts)
                if (a is None or b is None) and now - p["at"] < wait:
                    continue
                m = p["m"].pop(s)
                if self.fund_settled:
                    for i, (leg, row) in enumerate(((self.tx, a), (self.hl, b))):
                        self._book_leg(ts, s, leg, m["u"][i], m["mid"][i], m["r"][i], row)
                if not self.planner.boost_on or s in self.planner.boost:   # a market the rule does not run is
                    self._score_hour(ts, s, m, a, b)                       # not a flat hour of it
                self._paper_dirty = True
            if not p["m"]:
                del self._fund_pending[ts]
        self._close_late()
        turned =[s for s in sorted(self._gap_new) if self._gap_decide(s)]
        self._gap_new.clear()
        if turned:
            self.save_state()

    def _book_leg(self, ts: int, sym: str, leg: Leg, u: float, mid: float | None, polled: float | None,
                  row: tuple[float, float] | None) -> None:
        """One leg's funding payment for the hour that ended at `ts`: at the settled record when there is one
        (its USD per unit is the exchange's own mark x rate), else at the rate polled before the hour."""
        if not u:
            return
        px = mid or leg.mid(sym)                         # an hour nothing ran in has no price of its own
        if row is not None and (row[1] or not row[0]):
            rate, pay = row[0], -u * row[1]
        elif row is not None and px:                     # a record without its USD value: rate x a price of ours
            rate, pay = row[0], -u * px * row[0] / 100.0
        elif row is None and polled is not None and mid:
            rate, pay = polled, -u * mid * polled / 100.0
        else:
            self.journal.write("funding-skip", leg=leg.name, sym=sym, units=u, hour=ts,
                               why="no settled record and no fresh polled rate" if row is None
                               else "a settled record without its value, and no price")
            return
        if leg.paper:
            leg.funding_paid += pay
            self._paper_dirty = True
        L = self._ledger_at(ts)                          # the week it was paid in (12 Dec audit 2, clock-1)
        if leg is self.tx:
            L.funding_tx += pay
        else:
            L.funding_hl += pay
        self.journal.write("funding", leg=leg.name, sym=sym, units=u, rate_pct_h=rate, usd=round(pay, 6),
                           estimate=not leg.paper, settled=row is not None, hour=ts)

    def _score_hour(self, ts: int, sym: str, m: dict, a: tuple[float, float] | None,
                    b: tuple[float, float] | None) -> None:
        """One market-hour against Lighter's hourly Hedge boost: was the pair, when the hour ended, in the
        direction that closed the funding gap (dn_gap.py)? The ledger counts the hours; the journal keeps each."""
        u_tx, u_hl = m["u"]
        gap = None if a is None or b is None else a[0] - b[0]
        px = m["mid"][0]
        for row in (a, b):                               # an hour nothing ran in: the exchange's own mark
            if not px and row is not None and row[0] and row[1]:
                px = abs(row[1] / row[0]) * 100.0
        px = px or self.tx.mid(sym) or 0.0
        usd = abs(u_tx) * px
        held = sgn(u_tx) if usd >= 1.0 else 0            # dust is not a position
        covered = bool(held) and sgn(u_hl) == -held and abs(u_hl) >= abs(u_tx) * (1.0 - 1e-9)
        # the rule's own example counts in dollars ("$100 ... hedged for $50"): with the same units on both legs the
        # hedge is worth a hair less whenever its exchange's price is the lower one. Kept apart: nobody outside
        # Lighter knows whether that costs anything
        usd_hl = abs(u_hl) * m["mid"][1] if m["mid"][0] and m["mid"][1] else None
        res = dn_gap.classify(held, gap)
        L = self._ledger_at(ts)                          # the week it was paid in (12 Dec audit 2, clock-1)
        if res == "boosted":
            L.boosted_h += 1.0
            L.boosted_usd_h += usd
        elif res == "wrong":
            L.wrong_h += 1.0
        elif res == "nogap":
            L.nogap_h += 1.0
        elif res == "flat":
            L.flat_h += 1.0
        if res in ("boosted", "wrong", "nogap"):
            L.held_usd_h += usd
        if held and not covered:
            L.underhedged_h += 1.0
        self.journal.write("gap", sym=sym, hour=ts, primary_pct_h=None if a is None else a[0],
                           hedge_pct_h=None if b is None else b[0], gap_pct_h=None if gap is None else round(gap, 6),
                           held=held, usd=round(usd, 2), hedge_ratio=round(-u_hl / u_tx, 6) if u_tx else None,
                           covered=covered, hedge_usd=None if usd_hl is None else round(usd_hl, 2),
                           covered_usd=None if usd_hl is None or not held else bool(covered and usd_hl >= usd),
                           result=res)

    def _gap_decide(self, sym: str) -> bool:
        """dn.boost.auto: run the hours settled since the last look through the count (dn_gap.majority_dir), one
        by one, so a bot that was down decides as if it had been running. True when the direction changed."""
        if self.gap_auto is None or sym not in self.planner.boost or sym in self.boost_manual:
            return False
        a, b = self.settled.get((TX, sym)) or {}, self.settled.get((HEDGE, sym)) or {}
        seen = self.gap_hour.get(sym)
        todo = [h for h in sorted(set(a) & set(b)) if seen is None or h > seen]
        if not todo:
            return False
        window, lead = self.gap_auto
        old = d = self.planner.boost.get(sym, 0)
        acc = self.gap_lead.get(sym, 0)
        for h in todo:
            signs = [dn_gap.gap_sign(a[t][0] - b[t][0]) if t in a and t in b else 0
                     for t in range(h - (window - 1) * 3600, h + 1, 3600)]
            d, acc = dn_gap.majority_dir(signs, d, lead)
        self.gap_hour[sym], self.gap_lead[sym] = todo[-1], acc
        if d == old:
            return False
        self.planner.boost[sym] = d
        name = {1: "LONG primary / short hedge", -1: "SHORT primary / long hedge", 0: "not held"}
        self.journal.write("boost", sym=sym, old=old, new=d, why="gap", lead=acc, window_h=window, need=lead,
                           hour=todo[-1])
        log.warning("direction of %s: %s -> %s (over the last %d settled hours the primary's funding was the higher "
                    "one in %+d more than the lower; more than %d either way turns it)", sym, name[old], name[d],
                    window, acc, lead)
        return True

    def _book_funding(self, hours: int = 1) -> None:
        """One hourly funding payment per leg at the latest polled rate (+ = longs pay). Paper: it moves the
        simulated equity. Testnet/live: the venue moves the real equity; the ledger keeps this as an estimate.
        13 Dec audit, acct-3: `hours` > 1 (the computer slept, or a resumed paper bot was down: acct-1): a paper
        leg's positions stood still meanwhile and the venue would have charged each hour, so each is owed to it and
        booked by _book_owed. Testnet/live: one hour, as before."""
        stale = float(self.d["funding"]["stale_s"])
        for leg, venue in ((self.tx, TX), (self.hl, HEDGE)):
            for s in self.markets:
                u, r, mid = leg.exchange.pos_units(s), self.fb.get(venue, s), leg.mid(s)
                if hours > 1 and leg.paper and u:
                    n = self._fund_owed.get((leg.name, s), (0, u))[0]
                    self._fund_owed[(leg.name, s)] = (min(n + hours, FUNDING_BACK_H), u)
                    continue
                if not u or r is None or not mid:
                    continue
                age = self.clock() - self.fb.rate[(venue, s)][1]
                if age > stale:                          # polls failing: no rate to book (audit 8, L5c)
                    self.journal.write("funding-skip", leg=leg.name, sym=s, units=u, rate_age_s=round(age))
                    continue
                pay = -u * mid * r / 100.0
                if leg.paper:
                    leg.funding_paid += pay
                    self._paper_dirty = True
                if leg is self.tx:
                    self.ledger.funding_tx += pay
                else:
                    self.ledger.funding_hl += pay
                self.journal.write("funding", leg=leg.name, sym=s, units=u, rate_pct_h=r, usd=round(pay, 6),
                                   estimate=not leg.paper)

    def _book_owed(self) -> None:
        """13 Dec audit, acct-3: the hours a paper leg held its position while nothing ran (FUNDING_BACK_H at most),
        each booked, at the first fresh polled rate: no rate of those hours exists, so it is today's, and the record
        says `late` and `estimate`. Kept until a poll is fresh: the first tick after a wake often runs before the
        poller, and the hours were lost to a funding-skip."""
        stale = float(self.d["funding"]["stale_s"])
        for (name, s), (n, u) in list(self._fund_owed.items()):
            leg, venue = (self.tx, TX) if name == TX else (self.hl, HEDGE)
            r, mid = self.fb.get(venue, s), leg.mid(s)
            if r is None or not mid or self.clock() - self.fb.rate[(venue, s)][1] > stale:
                continue
            del self._fund_owed[(name, s)]
            pay = -u * mid * r / 100.0 * n
            leg.funding_paid += pay
            self._paper_dirty = True
            if leg is self.tx:
                self.ledger.funding_tx += pay
            else:
                self.ledger.funding_hl += pay
            self.journal.write("funding", leg=name, sym=s, units=u, rate_pct_h=r, usd=round(pay, 6), estimate=True,
                               late=True, hours=n)

    def _roll_epoch(self, now: float) -> None:
        e = epoch_start(now)
        # 12 Dec audit 2, clock-3: only forward. A clock stepped back over Monday 00:00 (a time sync) keeps booking
        # into the newer week, instead of archiving it and an empty copy of the old week after it
        if e > self.ledger.epoch:
            self._archive(self.ledger)
            self.ledger = Ledger(epoch=e)

    def _archive(self, L: Ledger) -> None:
        """A finished week: journalled as an `epoch` record, kept in self.ledgers, and its Ledger kept (clock-1)."""
        self.journal.write("epoch", **L.as_dict())
        self.ledgers.append(L.as_dict())
        self._closed[L.epoch] = L

    def _ledger_at(self, ts: float) -> Ledger:
        """12 Dec audit 2, clock-1: the ledger of the week an hour was paid in (`ts`, the hour's end). An hour paid
        before the current week began goes into that week's archived ledger, corrected in the journal by
        _close_late. A week archived before this process started (and not rebuilt at the restart) is not here: its
        hours go to the current week, as before.
        12 Dec audit 2 review: by epoch_start(ts - 1), as the skeptic's fix_notes ask. The hour paid at Monday 00:00
        was held Sunday 23:00-24:00: it is the old week's (its funding, boost and cost), and settles after the roll,
        so each Monday it adds one corrected `epoch` record of the old week."""
        e = epoch_start(ts - 1)
        if e >= self.ledger.epoch or e not in self._closed:
            return self.ledger
        self._late.add(e)
        return self._closed[e]

    def _close_late(self) -> None:
        """A finished week that took a late hour: its archived dict is replaced and a new `epoch` record is
        journalled; readers of the journal (dn report, dn_weekly, dn_matrix) take the last `epoch` record of a week."""
        for e in sorted(self._late):
            L = self._closed[e]
            for i in range(len(self.ledgers) - 1, -1, -1):
                if self.ledgers[i].get("epoch") == e:
                    self.ledgers[i] = L.as_dict()
                    break
            self.journal.write("epoch", **L.as_dict(), corrected=True)
        self._late.clear()

    # ------------------------------------------------------------------ planning
    def total_target_usd(self) -> float:
        """The pair notional (dn.leverage x collateral, dn.notional_usd when set), capped at 95% of EACH leg's own
        leverage on its live equity: margin does not net across the venues, so the leg with less binds."""
        cap = pair_notional(self.cfg)
        for leg in (self.tx, self.hl):
            eq = leg.equity()
            if eq is not None and eq > 0:
                cap = min(cap, eq * self.lev[leg.name] * 0.95)
        return max(cap, 0.0)

    def depth_caps(self) -> dict[str, float]:
        """Most notional one market may get: dn.depth.max_frac of the thinner side of the hedge book within
        dn.depth.within_bps (EMA). An emergency IOC on the whole hedge then stays inside that band."""
        f = float(self.d["depth"]["max_frac"])
        return {s: v * f for s, v in self.depth.ema.items()}

    def _plan(self, now: float) -> None:
        self.last_plan = now
        mids = {s: self.tx.mid(s) for s in self.markets if self.tx.mid(s)}
        adj = self.tuner.cost_adjustments(self.markets) if self.tuner.enabled else None
        # the level whose breach is timed below: carry.exit_below_pct_h, or the fixed-direction rule's own exit level
        below = self.planner.boost_exit_level() if self.planner.boost_on else self.d["carry"].get("exit_below_pct_h")
        for s in self.markets:
            p, c = self.plans[s], self.fb.carry_exit(s)
            if below is not None and p.dir and c is not None and c * p.dir < float(below):
                acc, at = self._shortfall.get(s, (0.0, now)) if self._below_since.get(s) else (0.0, now)
                dt = min(max(0.0, now - at), 2.0 * float(self.d["plan_every_s"]))   # no catch-up after a gap (N6)
                self._shortfall[s] = (acc + (float(below) - c * p.dir) * dt / 3600.0, now)
                self._below_since[s] = self._below_since.get(s) or now
            else:
                self._below_since[s] = None
                self._shortfall.pop(s, None)
        # 13 Dec audit 5, gap-2: the markets with nothing behind their plan on the primary (under the venue's minimum,
        # the dust test of sync_plans_to_positions) and no order of ours working or unsettled there: a turn of the
        # hourly rule leaves such a plan without the min hold (a held position, or a partly filled entry, keeps it)
        flat = {}
        for s in self.markets:
            sp, mid = self.tx.specs[s], self.tx.mid(s) or 0.0
            size = sp.floor_sz(abs(self.tx.exchange.pos_units(s)))
            dust = size < sp.min_base * (1.0 - 1e-9) or (mid > 0 and not self.venue_takes(self.tx, s, size, mid))
            cid = self.work[s]
            flat[s] = (dust and (cid is None or self.tx.exchange.order(cid) is None)
                       and not self.tx_unsettled(s))
        new, reasons, rebalanced = self.planner.plan(self.plans, self.fb, self.total_target_usd(), now,
                                                     self.last_rebalance, mids, cost_adj=adj,
                                                     hold_only=bool(self.hold_only), cap_usd=self.depth_caps(),
                                                     below_since=self._below_since,
                                                     shortfall={s: v[0] for s, v in self._shortfall.items()},
                                                     trimmed_at=self.trimmed_at, flat=flat)
        # 13 Dec audit 6, rev2-3: the min hold keeps what is HELD, not the whole plan. A partly filled entry went on
        # into the direction the rule had just left, to be closed again when the hold ended: it stops where it is
        # (changed_at kept, so the min hold runs on). A fully held position is unchanged
        for s in self.markets:
            p, cur = new[s], self.tx.exchange.pos_units(s)
            if f"{s}:exit-min-hold" in reasons and cur and sgn(cur) == sgn(p.units) and abs(p.units) > abs(cur):
                new[s] = MarketPlan(p.dir, p.usd * abs(cur) / abs(p.units), cur, p.changed_at)
                log.info("plan: %s keeps its min hold at what is held (%+.6f of %+.6f): the rest of the entry is "
                         "not placed", s, cur, p.units)
        # 13 Dec audit 6, noted-6: hold-only (the weekly budget spent) that starts in the middle of a turn of the
        # hourly rule. The turn's way back in is an entry, which hold-only refuses, so its exit ran on and the market
        # stayed flat, earning no points, until the next epoch. As a turn that meets hold-only already on
        # ('turn-waits-hold-only'), it keeps the old side: what is still held of it, never more (changed_at kept).
        # The turn's exit plan (case a) or its way back in while the old side is still closing (case b), made before
        # hold-only started. One whose old side is gone stays flat (no entry under hold-only), and an exit made under
        # hold-only (holding cost more than leaving) is not undone
        kept = []
        since = float(self.hold_only.get("since", 0.0)) if self.hold_only else None
        if since is not None and since > now:
            # 13 Dec audit 6, review E (noted-6): `since` is stamped when hold-only starts, inside a tick (_budget) or
            # by the safety loop (_hedge), after this tick read its `now`: the plans of this call, made under
            # hold-only, read as made before it and an exit the planner made under it was undone. Re-dated to this
            # plan's time and kept so: every plan of an earlier call is older, every plan from here on is not
            since = self.hold_only["since"] = now
        for s in self.markets if since is not None and self.planner.auto else ():
            p, cur, mid = new[s], self.tx.exchange.pos_units(s), mids.get(s)
            turning = (p.dir == 0 and self.planner.turned.get(s) == p.changed_at) or (cur and p.dir == -sgn(cur))
            if turning and cur and mid and p.changed_at < since and self.planner.boost.get(s, 0) == -sgn(cur) \
                    and self.venue_takes(self.tx, s, self.tx.specs[s].floor_sz(abs(cur)), mid):
                new[s] = MarketPlan(sgn(cur), abs(cur) * mid, cur, p.changed_at)
                kept.append(s)
                reasons.append(f"{s}:turn-waits-hold-only (hold-only came during the turn: the old side is kept "
                               f"at what is held, {cur:+.6f})")
        changed = any(new[s].changed_at != self.plans[s].changed_at for s in self.markets) or bool(kept)
        if self.d["entry"].get("basis_exit_on_revert") and self.d["entry"].get("basis_k") is not None:
            hold = turnover(self.cfg)["min_hold_h"] * 3600
            for s in self.markets:
                p, dev = new[s], self.basis.dev(s)
                # 13 Dec audit 6, rev2-5: only on a warm average. A cold one's first observation sets the mean to it,
                # so dev read 0 and every held market past its min hold was exited at the first plan after a start
                if p.dir and dev is not None and now - p.changed_at >= hold and p.dir * dev >= 0 \
                        and self.basis.warm(s) and self.tx.exchange.pos_units(s):
                    new[s] = MarketPlan(0, 0.0, 0.0, now)
                    reasons.append(f"{s}:exit (basis back at its mean, {dev:+.1f} bps)")
        # a cut back to the cap keeps changed_at (the min hold keeps running), so it is found by its reason: it used
        # to leave no log line or plan record, and its orders carried the reason of the plan before it (paper, 5 Dec)
        scaled = next((r for r in reasons if r.startswith("scaled")), None)
        cut = [s for s in self.markets if scaled and new[s].dir and new[s].changed_at == self.plans[s].changed_at
               and abs(new[s].units) < abs(self.plans[s].units)]
        for s in self.markets:
            c = self.fb.carry(s)
            rule = "boost" if self.planner.boost_on else "carry"         # which rule made the change
            if new[s].changed_at != self.plans[s].changed_at:
                tag = next((r for r in reasons if r.startswith(f"{s}:") or r.startswith("scaled")), f"{s}:plan")
                self.why[s] = f"{rule}: {tag} (carry {'' if c is None else f'{c:+.5f}'}%/h)"
            elif s in kept:                                                # noted-6
                self.why[s] = f"{rule}: {s}:turn-waits-hold-only (carry {'' if c is None else f'{c:+.5f}'}%/h)"
            elif s in cut:
                self.why[s] = f"{rule}: {scaled} (carry {'' if c is None else f'{c:+.5f}'}%/h)"
        self.plans = new
        if rebalanced:
            self.last_rebalance = now
        if changed or rebalanced or cut:
            self.save_state()
            log.info("plan: %s", "; ".join(reasons))
            self.journal.write("plan", reasons=reasons, carry={s: self.fb.carry(s) for s in self.markets},
                               cost_adj=adj, plans={s: p.__dict__ for s, p in self.plans.items()})

    def set_boost(self, sym: str, direction: int | None) -> str:
        """Console: the given direction of one market. 1 = long the primary leg / short the hedge, -1 the reverse,
        0 = not held. The planner exits the old direction (past the min hold) and then enters the new one; it lasts
        until a restart, so the config file must be changed too. Under the hourly rule (dn.boost.auto) a direction
        set here is left alone by the rule, also across restarts, until `boost <SYM> auto` (direction None)."""
        if sym not in self.plans:
            return f"unknown market {sym}; have {sorted(self.plans)}"
        if not self.planner.boost_on:
            return "this config does not run the fixed-direction rule (dn.boost.directions is empty)"
        name = {1: "LONG primary / short hedge", -1: "SHORT primary / long hedge", 0: "not held"}
        # 12 Dec audit 3, console-6: under the hourly rule only the markets the CONFIG lists keep their direction
        # across a restart (_restore_boost), so a direction for any other market is refused, as `auto` was, instead
        # of being accepted and silently lost at the next restart. Checked against the config, not planner.boost,
        # which an accepted console direction used to extend
        listed = (self.d.get("boost") or {}).get("directions") or {}
        if self.gap_auto is not None and sym not in listed:
            return (f"{sym} is not listed in dn.boost.directions: the hourly rule does not run it; add {sym} to "
                    f"dn.boost.directions in the config (and restart) to set its direction")
        if direction is None:
            if self.gap_auto is None:
                return "this config does not run the hourly rule (dn.boost.auto.window_h is 0)"
            if sym not in self.planner.boost:
                return f"{sym} is not listed in dn.boost.directions: the hourly rule does not run it"
            self.boost_manual.discard(sym)
            self._gap_new.add(sym)                       # the rule looks again at the next tick
            self.journal.write("boost", sym=sym, old=self.planner.boost.get(sym, 0), new=None, why="console: auto")
            self.save_state()
            return f"{sym}: back to the hourly rule (now {name[self.planner.boost.get(sym, 0)]})"
        if direction not in (1, -1, 0):
            return "direction must be 1 (long primary), -1 (short primary) or 0 (not held)"
        old = self.planner.boost.get(sym, 0)
        self.planner.boost[sym] = direction
        self.journal.write("boost", sym=sym, old=old, new=direction, why="console")
        if self.gap_auto is not None:
            self.boost_manual.add(sym)
            self.save_state()
            log.warning("boost direction of %s: %s -> %s (console); the hourly rule leaves it alone until "
                        "`boost %s auto`", sym, name[old], name[direction], sym)
            return (f"{sym}: {name[old]} -> {name[direction]} (the hourly rule leaves it alone until "
                    f"`boost {sym} auto`)")
        log.warning("boost direction of %s: %s -> %s (console); also change dn.boost.directions in the config",
                    sym, name[old], name[direction])
        return f"{sym}: {name[old]} -> {name[direction]} (until a restart: change dn.boost.directions too)"

    def goal_units(self, sym: str) -> float:
        """Signed TxFlow units this market should be at now (closes first when the direction flips)."""
        if self.exit_all or sym in self.disabled:
            return 0.0
        p = self.plans[sym]
        cur = self.tx.exchange.pos_units(sym)
        if cur and sgn(p.units) != sgn(cur):
            # 12 Dec audit, hedge-2: old-side dust worth less than the venue's own minimum can never be closed on its
            # own, so "close first" would hold the turn back for good. The new side is entered at once instead:
            # _execute sends that order as an entry across zero, which nets the dust. A plain exit (plan 0) leaves
            # such dust where it is: no order can trade it.
            # The test is the one _execute's whole-position close uses (venue_takes), so every dust size has exactly
            # one of the two. Once an entry netting the dust rests, it stays the choice until the dust is worth 5%
            # more (12 Dec review: where min_quote binds, every mid crossing of the line flipped a resting close and a
            # resting entry, a cancel and a place each time).
            mid = self.tx.mid(sym)
            if p.units and mid:
                dust = self.tx.specs[sym].floor_sz(abs(cur))
                cid = self.work[sym]
                o = self.tx.exchange.order(cid) if cid is not None else None
                netting = o is not None and o.status != "cancelling" and not o.reduce_only and o.is_ask == (cur > 0)
                if not self.venue_takes(self.tx, sym, dust / 1.05 if netting else dust, mid):
                    return p.units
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

    def entry_room(self, sym: str, px: float) -> float:
        """Units an entry order at `px` may still add under the primary leg's inventory cap. A plan is written in
        units at the price of that moment and the cap is the plan's dollars with nothing to spare, while the gate
        values the position an order would leave at the ORDER's price. So once the price is above the plan's, the
        plan's own units no longer fit, and asking for them is refused every time (11 Dec: SOL planned at 57.86 was
        entered from 57.99; after the first slice every order was vetoed "max-inventory" and the position sat at
        56% of its plan). The entry is sized to what the cap leaves instead: the same dollars, a few units less."""
        if not px or px <= 0:
            return 0.0
        cap = float(self.tx.risk.p["max_inventory_usd"])
        return max(0.0, (cap + 1e-6) / px - abs(self.tx.exchange.pos_units(sym)))

    def pair_step(self, sym: str) -> float:
        """The size step BOTH legs can trade: the coarser of the two exchanges' steps when it is a whole multiple
        of the finer one (Lighter, 11 Dec: XRP 0.01 on Robinhood Chain and 1 on Core; NVDA, AAPL, HYPE and others
        differ tenfold too). Otherwise the primary's own step, as before."""
        a = self.tx.specs[sym].step
        hs = self.hl.specs.get(sym)
        b = hs.step if hs is not None else a
        if b <= a * (1.0 + 1e-9):
            return a
        k = b / a
        return b if abs(k - round(k)) < 1e-6 else a

    def grid_slice(self, sym: str, cur: float, size: float, reduce: bool) -> float:
        """`size` of a primary-leg order, cut so that the position it leaves is a whole number of pair steps: a
        size the hedge leg can match to the unit. Without this the hedge of 230.22 XRP was 230: a fraction short
        for good, where Lighter's rule gives the full boost to a hedge "the same or larger". An entry never adds
        more than asked. A reduction lands on the step at or below its target, so no remainder is left that no
        order could trade (it cuts up to one step more than asked, never more than the position)."""
        sp = self.tx.specs[sym]
        g = self.pair_step(sym)
        if g <= sp.step * (1.0 + 1e-9):
            return sp.floor_sz(size)
        a = abs(cur)
        if reduce:
            left = math.floor((a - size) / g + 1e-7) * g
            return sp.floor_sz(max(0.0, min(a, a - left)))
        new = math.floor((a + size) / g + 1e-7) * g
        return sp.floor_sz(max(0.0, new - a))

    def cross_slice(self, sym: str, cur: float, new: float) -> float:
        """Size of a primary entry that crosses zero (12 Dec audit, hedge-2: a turn whose old side `cur` is dust
        under the venue's minimum): all of the dust, plus at most `new` units on the new side, cut so the position
        it leaves is a whole number of pair steps there. 0 when not even one pair step fits."""
        part = self.grid_slice(sym, 0.0, new, False)
        return self.tx.specs[sym].floor_sz(abs(cur) + part) if part > 0 else 0.0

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
        goal = self.goal_units(sym)
        diff = goal - cur
        # its hedge must be tradable. Both at this leg's mid (12 Dec audit, hedge-4: the hedge's min_base is no
        # longer padded, so it is compared with this order's size in units, not at the other venue's price)
        min_usd = max(self.min_usd(self.tx, sym, mid), self.min_usd(self.hl, sym, mid))
        buy = diff > 0
        # 12 Dec audit, hedge-2: a goal on the other side of a held position only comes from goal_units' dust rule;
        # that order is an ENTRY across zero (not reduce-only: it nets the dust and opens the new side)
        cross = cur != 0 and goal != 0 and sgn(goal) != sgn(cur)
        reduce = cur != 0 and sgn(diff) != sgn(cur) and not cross
        small = 0.0
        # (12 Dec review C, hedge-4: floored, as every size below is. A trim cut of exactly one minimum order, now
        # that min_base is not padded, came back from goal - cur as 0.00019999999999999998 and read as under the
        # minimum, so the maker trim was never sent)
        if sp.floor_sz(abs(diff)) * mid < min_usd:
            # 12 Dec audit, hedge-1/2/3: what is left is under the minimum order. Cancelling here used to cancel the
            # very order whose remainder (after a partial fill) would have landed the position on the pair grid or
            # closed it, and nothing ever closed what was left. A resting order that can only move the position
            # toward the goal (its side, its reduce-only flag, at most what is left) is kept and repriced below like
            # any other. With no order resting, the one new order sent from here is a reduce-only close of the
            # WHOLE position, down to the venue's own minimum (closing dust lowers risk; the hedge leg follows).
            # (12 Dec review, hedge-1: the other is an entry top-up that lands an off-grid position on the pair grid.
            # The reprice block cancels a kept remainder whenever the touch moves (a modify could fill twice); this
            # places it again at the new touch, else the primary stayed off the grid for good. What it leaves
            # unhedged is at most one pair step, under tol.)
            # 12 Dec audit 2, combo-1: a reduction is sized by grid_slice to land on the pair step AT OR BELOW its
            # goal, up to one pair step more than diff. Its remainder after a partial fill is kept too when it lands
            # the position on the pair grid, at most that grid target (it was cancelled, and the primary stayed off
            # the grid for good)
            grid_cut = (self.grid_slice(sym, cur, abs(diff), True)
                        if reduce and diff and sgn(goal) == sgn(cur) else 0.0)
            if (o is not None and o.status != "cancelling" and diff and o.is_ask != buy and o.reduce_only == reduce
                    and (o.size <= abs(diff) + sp.step / 2
                         or (grid_cut > 0 and o.size <= grid_cut + sp.step / 2
                             and self.on_pair_grid(sym, abs(cur) - o.size)))):
                small = o.size
            elif (o is None and reduce and sgn(goal) != sgn(cur)
                    and self.venue_takes(self.tx, sym, sp.floor_sz(abs(cur)), mid)):
                small = sp.floor_sz(abs(cur))            # (floored: a float sum reads 0.0001 as 0.0000999...)
            elif o is None and diff and cur and not reduce and not cross and not self.on_pair_grid(sym, cur):
                top = self.grid_slice(sym, cur, abs(diff), False)
                if self.on_pair_grid(sym, abs(cur) + top) and self.venue_takes(self.tx, sym, top, mid):
                    small = top
            elif o is None and grid_cut > 0 and not self.on_pair_grid(sym, cur):
                # 12 Dec audit 2, combo-1: the reduction's own top-up. Nothing rests (the reprice below cancels a kept
                # remainder when the touch moves), the position is off the pair grid on the goal's side: a reduce-only
                # order lands it on the grid step at or below the goal, as grid_slice sizes any reduction. Once there
                # this branch is off (on the grid), and an entry back up never fits (grid_slice floors it)
                if self.on_pair_grid(sym, abs(cur) - grid_cut) and self.venue_takes(self.tx, sym, grid_cut, mid):
                    small = grid_cut
            if small <= 0:
                if o is not None and o.status != "cancelling":
                    await self.send(self.tx, [Cancel(sym, o.cid)])
                return
        if small > 0:
            size = small
        else:
            size = min(abs(diff), self.d["entry"]["slice_usd"] / mid)
            if reduce:
                size = min(size, abs(cur))
            size = self.cross_slice(sym, cur, size - abs(cur)) if cross else self.grid_slice(sym, cur, size, reduce)
            if size <= 0 or size * mid < min_usd:
                return
        blockers = self.exit_blockers(sym) if reduce else self.entry_blockers(sym, size if buy else -size)
        if reduce and not blockers and not self.delever and not self.exit_all and self.basis.warm(sym):
            blockers = self.basis_blockers(sym, size if buy else -size)   # voluntary exits wait for a fair basis
        if blockers:
            hard = [b for b in blockers if b in HARD_BLOCKERS]
            if hard and o is not None and o.status != "cancelling":
                await self.send(self.tx, [Cancel(sym, o.cid)])
                self.journal.write("cancel", sym=sym, cid=o.cid, why=hard[0])
            if reduce and "hedge-no-book" in blockers and now - self._no_book_said.get(sym, -1e18) >= 60.0:
                # 13 Dec audit 6, rev2-4: this wait has no end; it is said (once a minute), not kept silent
                self._no_book_said[sym] = now
                log.warning("%s exit held: the hedge venue's %s book is one-sided (no mid), so the hedge could not "
                            "follow; it goes once that book is whole", sym, sym)
            return
        why = ("exit: console exit or loss halt" if self.exit_all else "exit: market switched off"
               if sym in self.disabled else self.why.get(sym) or "carry")
        if self.d["entry"].get("mode") == "taker":
            await self._take(sym, buy, size, reduce, why, o)
            return
        px = self._touch_price(sym, buy)
        if px is None:
            return
        if not reduce:
            room = sp.floor_sz(self.entry_room(sym, px))
            have = abs(cur) if cross else 0.0            # a cross nets the old-side dust first: room is the new side's
            if room < size - have:                       # the price is above the plan's: the cap's dollars decide
                size = self.cross_slice(sym, cur, room) if cross else self.grid_slice(sym, cur, room, False)
                if size <= 0 or size * mid < min_usd:    # nothing tradable fits: the entry is as big as it gets here
                    if o is not None and o.status != "cancelling":
                        await self.send(self.tx, [Cancel(sym, o.cid)])
                        self.journal.write("cancel", sym=sym, cid=o.cid, why="entry: the inventory cap is reached "
                                                                             "at this price")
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
                new = min(o.size, size)
                # A Modify carries a size of its own. If the resting order fills while the Modify is on its way, the
                # Modify then rests its FULL size again (the paper book does that, and so does any venue whose
                # modify sets the open amount), so up to o.size + new can fill. A Modify is sent only while even that
                # stays inside what is left of the plan; otherwise the order is cancelled and placed again once it
                # is gone: a fill that meets a cancel is just a fill. (11 Dec: the last slice of an entry filled
                # 0.00208 while its reprice travelled, the reprice re-armed 0.00212 and that filled too: 87% past
                # the plan, and more than the hedge leg's cap let it hedge.)
                if (reduce and o.reduce_only and o.size >= sp.floor_sz(abs(cur)) - sp.step / 2
                        and not self.venue_takes(self.tx, sym, o.size, mid)):
                    # 12 Dec audit 2, combo-2: the remainder of a close of the WHOLE position, under the venue's
                    # minimum. Cancelled for a reprice it could never be placed again (dust on an exit, for good).
                    # It stays where it is, at its old price: no Modify either (when this was written the paper
                    # book did not hold a reduce-only order to the position, so a Modify that crossed a fill could
                    # sell past flat; paper holds it since 12 Dec audit 3, papersim-1, and the rule is kept)
                    return
                if o.size + new > abs(diff) + sp.step / 2:
                    await self.send(self.tx, [Cancel(sym, o.cid)])
                    self.journal.write("cancel", sym=sym, cid=o.cid, why="reprice: a modify could fill twice here")
                else:
                    await self.send(self.tx, [Modify(sym, o.cid, px, new, is_ask=o.is_ask)], why=why)
            return
        cid = self.next_cid()
        res = await self.send(self.tx, [Place(sym, not buy, px, size, cid, tif="post_only", reduce_only=reduce,
                                              tag="exit" if reduce else "entry")], why=why)
        if res[0] is not None and res[0].ok:
            self.work[sym] = cid
            self.placed[cid] = (now, self.d["entry"]["offset_ticks"])
            if len(self.placed) > 5000:
                for old in sorted(self.placed)[:2500]:
                    del self.placed[old]

    async def _take(self, sym: str, buy: bool, size: float, reduce: bool, why: str, o) -> None:
        """entry.mode taker (dYdX: maker fills are unsupported on its thin books): an IOC within taker_slip_bps of
        the touch, sized to at most taker_depth_frac of the size quoted within taker_touch_bps of the touch, so our
        own order never eats the top quotes that set the premium (audit 8, M3: the whole depth inside the 40 bps
        limit let one slice take 12x the touch); slices on one market at least taker_gap_s apart, so the quotes
        can refill. The hedge follows."""
        if o is not None and o.status != "cancelling":
            await self.send(self.tx, [Cancel(sym, o.cid)])       # no resting order in taker mode
            return
        if self.unwind_live(self.tx, sym) or now_busy(self, sym):
            return
        e, sp, bk = self.d["entry"], self.tx.specs[sym], self.tx.book(sym)
        now = self.clock()
        if now - self._last_take.get(sym, -1e18) < float(e["taker_gap_s"]):
            return
        touch = bk.best_ask if buy else bk.best_bid
        if not touch:
            return
        slip, near = float(e["taker_slip_bps"]) / 1e4, float(e["taker_touch_bps"]) / 1e4
        px = self.tx.px(sym, touch * (1 + slip) if buy else touch * (1 - slip), up=not buy)
        lim = touch * (1 + near) if buy else touch * (1 - near)
        levels = sorted(bk.asks.items()) if buy else sorted(bk.bids.items(), reverse=True)
        depth = sum(sp.sz_f(s) for p, s in levels if (sp.px_f(p) <= lim if buy else sp.px_f(p) >= lim))
        size = sp.floor_sz(min(size, depth * float(e["taker_depth_frac"])))
        pos = self.tx.exchange.pos_units(sym)
        cross = not reduce and pos != 0 and (pos > 0) != buy   # 12 Dec audit, hedge-2: an entry that nets old dust
        have = abs(pos) if cross else 0.0
        if not reduce:
            size = min(size, sp.floor_sz(self.entry_room(sym, px)) + have)   # the gate counts at the IOC's limit price
        size = self.cross_slice(sym, pos, size - have) if cross else self.grid_slice(sym, pos, size, reduce)
        mid = self.tx.mid(sym) or touch
        # 12 Dec audit, hedge-2/3: the reduce-only close of the WHOLE position may go below the padded minimum, down
        # to the venue's own (_execute sends one only when the goal is flat or on the other side); so may the entry
        # top-up that lands an off-grid position on the pair grid (12 Dec review, hedge-1). Both minimums at this
        # leg's mid, as in _execute (hedge-4)
        whole = reduce and size == sp.floor_sz(abs(pos)) and self.venue_takes(self.tx, sym, size, mid)
        land = (not reduce and not cross and pos != 0 and not self.on_pair_grid(sym, pos)
                and self.on_pair_grid(sym, abs(pos) + size) and self.venue_takes(self.tx, sym, size, mid))
        if size <= 0 or (size * mid < max(self.min_usd(self.tx, sym, mid), self.min_usd(self.hl, sym, mid))
                         and not whole and not land):
            return
        cid = self.next_cid()
        self._last_take[sym] = now
        await self.send(self.tx, [Place(sym, not buy, px, size, cid, tif="ioc", reduce_only=reduce,
                                        tag="exit" if reduce else "entry")], why=why)

    # ------------------------------------------------------------------ hedging (Hyperliquid IOC)
    def _should_take(self, sym: str, net: float, now: float) -> str | None:
        """Why the hedge must cross the spread now, or None to keep it as a maker order."""
        if self.d["hedge"]["mode"] != "maker_first":
            return "mode taker"
        if self.flattening or self.urgent_flatten:
            return "flattening"
        if self._closing:
            return "closing"                             # shutdown: hedge with IOCs, never leave an order resting
        if self.delever and self.delever["urgent"]:
            return "delever"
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
        # (13 Dec audit, disk-4: due() also after the wall clock stepped back past hedge_at, which blocked the hedging
        # of this market for as long as the step; hedge_cid stays set after a filled IOC, as the rate limit wants)
        if not due(now, self.hedge_at[sym], self.d["hedge"]["retry_s"]) and self.hedge_cid[sym] is not None:
            return
        if self.naked_usd(sym) < self.venue_min_usd(self.hl, sym):
            self.hedge_fail.pop(sym, None)               # nothing hedgeable left: any old back-off is over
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
        last = False
        if size <= 0 or size * mid < self.min_usd(self.hl, sym, mid):
            # 12 Dec audit, hedge-3: the hedge leg's last remainder is closed below the padded minimum, down to the
            # venue's own, when that one reduce-only order closes the WHOLE hedge position and leaves a smaller net
            # (the primary is flat or nearly so). This never opens or grows a hedge.
            whole = sp.floor_sz(abs(hl_u))
            last = (whole > 0 and sgn(hl_u) == (1 if sell else -1) and abs(net) >= abs(hl_u) - sp.step / 2
                    and abs(net - sgn(net) * whole) < abs(net) and self.venue_takes(self.hl, sym, whole, mid))
            if last:
                size = whole
        if not last and (size <= 0 or size * mid < self.min_usd(self.hl, sym, mid)):
            if mk is not None and mk.status != "cancelling":    # a resting hedge for a net that is gone: urgent
                await self.send(self.hl, [Cancel(sym, mk.cid)], urgent=True)
            return
        reduce = hl_u != 0 and sgn(hl_u) == (1 if sell else -1) and size <= abs(hl_u) + 1e-12
        if self.flattening and not reduce:
            return                                       # while flattening, never re-open a leg being closed
        take = self._should_take(sym, net, now)
        # (13 Dec audit 6, noted-4: a retry time beyond the 30 s cap is a backward clock step, not a back-off: over)
        if not take and mk is None and now < self.hedge_fail.get(sym, (0, 0.0))[1] <= now + 30.0:
            return              # the venue refused the last maker hedge: back off; an escalation never waits (audit 6)
        if mk is not None:
            # a resting maker hedge: keep it while it matches; otherwise cancel (re-placed next tick)
            if mk.status == "cancelling":
                return
            target = bk.best_ask if sell else bk.best_bid
            moved = abs(mk.price - target) >= max(sp.tick, mid * self.d["hedge"]["maker_reprice_bps"] / 1e4)
            wrong = (mk.is_ask != sell or abs(mk.size - size) > sp.step / 2
                     or (moved and now - mk.modified >= self.d["hedge"]["maker_min_rest_s"]))
            if take or wrong:      # only a reprice is routine; an escalation or a wrong side/size is urgent
                stale_side = mk.is_ask != sell or abs(mk.size - size) > sp.step / 2
                await self.send(self.hl, [Cancel(sym, mk.cid)], why=f"hedge: {take or 'touch moved or net changed'}",
                                urgent=bool(take) or stale_side)
            return
        cid = self.next_cid()
        why = f"hedge: TxFlow net {net:+.6f} units{f' ({take})' if take else ''}"
        if take:
            touch = bk.best_bid if sell else bk.best_ask
            slip = self.d["hedge"]["slip_bps"] / 1e4
            px = self.hl.px(sym, touch * (1 - slip) if sell else touch * (1 + slip), up=not sell)
            op = Place(sym, sell, px, size, cid, tif="ioc", reduce_only=reduce, tag="hedge")
            self.hedge_cid[sym], self.hedge_at[sym] = cid, now
        else:
            touch = bk.best_ask if sell else bk.best_bid              # join the passive side: a maker hedge
            px = touch
            op = Place(sym, sell, px, size, cid, tif="post_only", reduce_only=reduce, tag="hedge")
        self.hedge_touch[cid] = bk.best_bid if sell else bk.best_ask
        res = await self.send(self.hl, [op], why=why)
        if res[0] is None:
            # the GATE refused it. A cap of the hedge leg (its inventory, leverage or liquidation room) does not go
            # away by waiting, so the legging guard cuts the excess now instead of leaving it naked for legging.max_s
            # (11 Dec: an entry filled past its size, the hedge of the excess was refused 116 times in 30 s while
            # the price ran 13 bps, then the guard cut it)
            v = self._refused.get((self.hl.name, sym, "hedge"))
            if v is not None and v[1] >= now and v[0].startswith(HEDGE_CANNOT):
                self.hedge_refused[sym] = (v[0], now)
            quiet = now - self._hedge_noted.get(sym, -1e18) < 10.0   # the same unsent hedge every tick: one
            if not quiet:                                            # journal record per 10 s, not four a second
                self._hedge_noted[sym] = now
        else:
            quiet = False
            self.hedge_refused.pop(sym, None)
            self._hedge_noted.pop(sym, None)
        if res[0] is not None and not res[0].ok:         # the VENUE refused it: retry 2 s, 4 s ... 30 s
            n = min(self.hedge_fail.get(sym, (0, 0.0))[0] + 1, 5)
            self.hedge_fail[sym] = (n, now + min(30.0, self.d["hedge"]["retry_s"] * 2 ** n))
        elif res[0] is not None:
            self.hedge_fail.pop(sym, None)
        if op.tif == "ioc":
            if res[0] is None or not res[0].ok:
                self.hedge_cid[sym] = None if res[0] is None else cid
            if res[0] is not None and res[0].ok and take not in ("mode taker", "flattening", "delever", "closing"):
                day = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
                if self.taker_day[0] != day:
                    self.taker_day = [day, 0.0]
                self.taker_day[1] += size * mid
                cap = float(self.d["hedge"]["taker_cap_usd_day"])
                if cap > 0 and self.taker_day[1] > cap:
                    tomorrow = (int(now // 86400) + 1) * 86400.0
                    self._set_hold_only(f"taker hedges ${self.taker_day[1]:.0f} today > cap ${cap:.0f}", tomorrow)
        elif (res[0] is not None and res[0].ok) or self.hl.exchange.order(cid) is not None:
            self.mhedge[sym] = cid                       # an unknown outcome the adapter still tracks counts too
        if len(self.hedge_touch) > 2000:
            for old in sorted(self.hedge_touch)[:1000]:
                del self.hedge_touch[old]
        if quiet:
            return
        self.journal.write("hedge", sym=sym, net=net, side="sell" if sell else "buy", sz=size, px=px, tif=op.tif,
                           why=take, reduce_only=reduce, ok=None if res[0] is None else res[0].ok,
                           detail=None if res[0] is None else res[0].detail,
                           refused=self.hedge_refused[sym][0] if res[0] is None and sym in self.hedge_refused else None)

    async def _legging_guard(self, sym: str, now: float) -> None:
        lg = self.d["legging"]
        net_units = self.tx.exchange.pos_units(sym) + self.hl.exchange.pos_units(sym)
        mid = self.tx.mid(sym)                      # TxFlow terms: the unhedged fills' prices are TxFlow prices
        if mid is None and self.hl.mid(sym):
            mid = self.hl.mid(sym) * (1 + self.basis.ema.get(sym, 0.0) / 1e4)
        if mid is None:
            return
        # "naked" is judged at the hedge's price, the price tol() and _hedge value the hedge at (12 Dec review C: at
        # the primary's mid, a premium or discount shifted the line off the smallest hedge _hedge sends, so a net it
        # would never hedge read naked, or one it hedges never escalated); `mid` stays for the adverse move
        hmid = self.hl.mid(sym) or mid
        if abs(net_units) * hmid <= self.tol(sym):
            if self.naked_since[sym] is not None:
                self.journal.write("hedged", sym=sym, after_s=round(now - self.naked_since[sym], 2))
            self.naked_since[sym] = None
            self.naked_ref[sym] = None
            self.hedge_refused.pop(sym, None)
            self._leg_cancelled.discard(sym)
            self._leg_uncounted.discard(sym)
            return
        if self.naked_since[sym] is None:
            self.naked_since[sym] = now
            # a maker fill is at the touch: measure from it. A taker fill crossed the spread, so its price sits half
            # a spread from the mid (20-25 bps on dYdX XMR) and read as "adverse" at once: measure from the mid
            # the fill left, i.e. how far the market moved while naked (paper run 27 Oct)
            # (the mid at the fill itself when the venue gave one, else the mid now; audit 9, N4)
            taker = self.d["entry"].get("mode") == "taker"
            fm = self._fill_mid.get(sym)
            at_fill = fm[0] if fm and now - fm[1] < 5.0 else mid
            self.naked_ref[sym] = at_fill if taker else (self.unhedged_vwap(sym, sgn(net_units)) or mid)
            return
        if self.naked_since[sym] > now:
            # 13 Dec audit, disk-4: the wall clock stepped back while naked. How long it has been naked is unknown, so
            # its time is up (waiting for the clock to catch up left it naked for as long as the step)
            self.naked_since[sym] = now - lg["max_s"]
        age = now - self.naked_since[sym]
        ref = self.naked_ref[sym] or mid
        adverse = (ref - mid) / ref * 1e4 if net_units > 0 else (mid - ref) / ref * 1e4
        # the gate just refused this hedge for a reason that waiting does not cure (HEDGE_CANNOT): no timer. Only a
        # refusal of the last ticks counts: an older one says nothing about the net as it is now
        refused = self.hedge_refused.get(sym)
        if refused is not None and now - refused[1] > 2.0:
            refused = None
        if refused is None and age < lg["max_s"] and adverse < lg["max_gap_bps"]:
            return
        if self.hedge_busy(sym) and age < self.d["hedge"]["stale_s"] and adverse < lg["max_gap_bps"]:
            return    # a hedge in flight decides, unless it is overdue or the price ran away (audit L3, audit-2 N1)
        # naked too long or too far, or not hedgeable at all: cut the excess where it sits (reduce-only IOC), then
        # cool down
        first = now >= self.cooldown_until
        # 13 Dec audit 6, rev2-1: the leg that holds the excess may not be able to take the cut at all (its book has
        # no mid, its venue is down: a hedge left naked on a one-sided book). Nothing is sent then, so nothing is
        # counted or journalled as a forced flatten; the count waits for the first pass that can send the cut
        cut = (self.tx if sgn(self.tx.exchange.pos_units(sym)) == sgn(net_units) and self.venue_up(self.tx) else
               self.hl if sgn(self.hl.exchange.pos_units(sym)) == sgn(net_units) and self.venue_up(self.hl) else None)
        if cut is None or not cut.book(sym).mid:
            if first:
                self._leg_uncounted.add(sym)
            if now - self._leg_stuck_said.get(sym, -1e18) >= 60.0:
                self._leg_stuck_said[sym] = now
                log.error("LEGGING: %s naked %+.6f units ($%.0f) for %.1f s, %.1f bps adverse: the leg that holds it "
                          "cannot trade (%s), entries stay blocked until it can be cut", sym, net_units,
                          abs(net_units) * mid, age, adverse,
                          "venue down" if cut is None else f"{cut.name} book has no mid")
        elif first or sym in self._leg_uncounted:
            self._leg_uncounted.discard(sym)
            why = (f"the hedge leg cannot take it ({refused[0]})" if refused is not None and age < lg["max_s"]
                   and adverse < lg["max_gap_bps"] else "naked too long" if age >= lg["max_s"] else "the price ran")
            self.ledger.forced_flattens += 1
            log.error("LEGGING: %s naked %+.6f units ($%.0f) for %.1f s, %.1f bps adverse (%s): flattening the excess",
                      sym, net_units, abs(net_units) * mid, age, adverse, why)
            self.journal.write("leg_flatten", sym=sym, net_units=net_units, age_s=round(age, 2),
                               adverse_bps=round(adverse, 2), why=why)
        self.cooldown_until = now + lg["cooldown_s"]    # every pass: entries stay blocked while the leg is naked
        if first:
            self.save_state()                        # a restart inside the cooldown must not re-enter (N14)
        # rev2-1: once per naked episode. Cancelled on every pass, another market's exit (not held by the cooldown)
        # was placed and cancelled twice a second while a naked hedge could not be cut. New entries stay held by
        # "legging-cooldown" and this market's new orders by "naked-leg". Done once the cancels went out (a cancel
        # the request budget deferred is tried again on the next pass)
        if sym not in self._leg_cancelled:
            await self._cancel_work("legging")
            left = [self.tx.exchange.order(c) for c in self.work.values() if c is not None]
            if all(o is None or o.status == "cancelling" for o in left):
                self._leg_cancelled.add(sym)
        mk = self.maker_hedge(sym)
        if mk is not None:                           # a resting hedge could still fill: cancel it, act next tick
            if mk.status != "cancelling":
                await self.send(self.hl, [Cancel(sym, mk.cid)])
            return
        tx_u, hl_u = self.tx.exchange.pos_units(sym), self.hl.exchange.pos_units(sym)
        net_units = tx_u + hl_u + self._hedge_inflight_units(sym)   # re-read after the await; a younger hedge IOC
        if abs(net_units) * hmid <= self.tol(sym) or sgn(net_units) != sgn(tx_u + hl_u):   # still counts
            return
        if sgn(tx_u) == sgn(net_units) and self.venue_up(self.tx):
            await self._unwind(self.tx, sym, min(abs(net_units), abs(tx_u)), why="risk: legging guard (naked leg)")
        elif sgn(hl_u) == sgn(net_units) and self.venue_up(self.hl):
            await self._unwind(self.hl, sym, min(abs(net_units), abs(hl_u)), why="risk: legging guard (naked leg)")

    async def _unwind(self, leg: Leg, sym: str, units: float, why: str | None = None) -> None:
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
        px = leg.px(sym, raw, up=sell)                   # rounded TOWARD the mid: stays inside the cap
        # sized at the LIMIT price, with a margin: the gate checks price x size there (audit-3 HIGH-1)
        size = sp.floor_sz(min(units, abs(pos), self.cfg["risk"]["max_order_usd"] * 0.98 / px))
        # the venue's minimum, rounded up; valued at the order's own price (12 Dec audit, hedge-4: min_base is no
        # longer padded, so at the mid a buy's limit above it could round under min_base)
        # 12 Dec audit 2, exits-3: a true ceiling, as tol() rounds. floor + one step added a whole step when the
        # minimum is already on the grid (min_base binding, now unpadded): asked to cut one minimum, it sent two
        min_px = self.min_usd(leg, sym, px)
        k = math.ceil(min_px / px / sp.step - 1e-9)
        if sp.sz_f(k) * px < min_px:                     # a float hair under the minimum: one step more
            k += 1
        mn = sp.sz_f(k)
        if size < mn:
            size = min(sp.floor_sz(abs(pos)), mn)                            # never more than the position
        # 12 Dec audit 2, exits-1: the venue's own test (min_base in units, min_quote at this order's price). Valued
        # at a sell's limit, 14 bps under the mid, a long of exactly min_base read as dust and was never closed.
        # 12 Dec audit 2 review: without venue_takes' 1% min_quote slack. That slack is for callers that value at the
        # mid; this order is valued at its own limit, as the venue values it, so the slack counted twice and a close
        # worth $10.00-10.10 where min_quote ($10) binds was held back while _flatten_step kept asking for it
        if size <= 0 or size < sp.min_base * (1.0 - 1e-9) or size * px < sp.min_quote * (1.0 - 1e-9):
            return             # dust under the venue's minimum: it would be refused on every tick (audit 6, N3)
        cid = self.next_cid()
        why = why or ("delever (taker)" if self.delever and self.delever["urgent"] else "risk: unwind")
        self._unwind_busy.add(key)                       # reserved across the await: one unwind at a time (N3)
        try:
            res = await self.send(leg, [Place(sym, sell, px, size, cid, tif="ioc", reduce_only=True, tag="unwind")],
                                  why=why)
        finally:
            self._unwind_busy.discard(key)
        if res[0] is not None and res[0].ok:
            self.unwind_cid[key] = cid
            self.unwind_at[key] = self.clock()
        elif res[0] is None and leg.risk.last_veto == "self-cross":
            log.warning("unwind of %s on %s blocked by our own order: cancelling that market's orders", sym, leg.name)
            await self.send(leg, [CancelAll(sym)])       # `work` stays: _execute sees the order go (N3)

    # ------------------------------------------------------------------ guards
    def _delever_guard(self, now: float) -> None:
        """AUTO-DELEVERAGE. Each leg's liquidation distance is watched on its own (margin does not net across the
        venues). Below T (threshold_pct): every held market is trimmed on BOTH legs by one factor r, chosen so every
        leg is back at T x target_headroom: D(k) = (equity - k x maint) / (k x notional) >= T' gives
        k <= equity / (notional x T' + maint), maint implied by the venue's own distance. Trims go out as maker
        exits (the hedges follow); IOCs only if the distance keeps shrinking (urgent: below T x urgent_frac, or
        still below T after maker_wait_s). Never one leg alone: TxFlow is trimmed and the hedge follows it."""
        dl = self.d["deleverage"]
        L = self.ledger
        worst = None                                     # (distance / T, leg, sym, distance, T)
        for leg in (self.tx, self.hl):
            joint = self.leg_liq_pct(leg)                # risk-1: None with one market held (nothing changes then)
            for s in self.markets:
                if not leg.exchange.pos_units(s):
                    continue
                ld = leg.exchange.liq_distance_pct(s)
                if ld is None:
                    continue
                attr = "worst_liq_tx" if leg is self.tx else "worst_liq_hl"
                cur = getattr(L, attr)
                setattr(L, attr, ld if cur is None else min(cur, ld))
                # 13 Dec audit, risk-1: a joint move of the leg's markets liquidates it sooner than any one market
                # reads: the guard judges the nearer of the two
                if joint is not None:
                    ld = min(ld, joint)
                t = self.threshold_pct(s)
                if worst is None or ld / t < worst[0]:
                    worst = (ld / t, leg, s, ld, t)
        dv = self.delever
        if dv is not None:
            if dv["t"] > now:
                # 13 Dec audit 6, noted-2: a backward clock step past its start held the maker wait and the stall
                # rule for the step: re-dated to now
                dv["t"] = now
            done = all(self._trim_left_usd(s) < self._trim_min_usd(s) for s in self.markets) and \
                all(self.naked_usd(s) <= self.tol(s) for s in self.markets)
            if not done and now - dv["t"] > 4 * dl["maker_wait_s"]:
                # stalled (no order could make progress): say so and let the guard start afresh (audit 5, M3)
                log.error("deleverage stalled for %.0f s: clearing it; positions %s", now - dv["t"],
                          {s: self.tx.exchange.pos_units(s) for s in self.markets})
                self.journal.write("delever_stalled", after_s=round(now - dv["t"], 1))
                self.delever = None
                self._delever_at = now
                self._delever_last_ratio = 1e9
                return
            if done:
                cost = self._cost_so_far() - dv["cost0"]
                L.delever_cost_usd += cost
                L.delever_usd += max(0.0, dv["usd0"] - self.leg_gross(self.tx))
                self.journal.write("delever_done", after_s=round(now - dv["t"], 1), cost_usd=round(cost, 4),
                                   urgent=dv["urgent"])
                log.warning("deleverage done in %.0f s (cost $%.2f)", now - dv["t"], cost)
                self.delever = None
                self._delever_at = now
                self._delever_last_ratio = worst[0] if worst is not None else 1e9
                self.save_state()
            else:
                if worst is not None and worst[0] < 1.0:     # still under T: deepen when a bigger cut is needed (L2)
                    r2 = self._trim_factor()
                    # only over plans a trim may lower (12 Dec review: a turn, which the trim leaves alone, read
                    # "deeper" on every tick, and each tick cut every OTHER market again by r2: ETH 1.0 -> 0.60 in
                    # ten ticks while BTC turned)
                    deeper = any(abs(self.tx.exchange.pos_units(s)) * r2 < abs(self.plans[s].units) * 0.95
                                 for s in self.markets if self._trimmable(s))
                    # (12 Dec audit, risk-1: the event is journalled only when a plan was actually lowered)
                    if deeper and self._apply_trim(r2, f"delever deeper x{r2:.2f}: {worst[1].name} {worst[2]} "
                                                       f"{worst[3]:.2f}% < T {worst[4]:.2f}%", now):
                        self.journal.write("delever_deeper", factor=round(r2, 4), distance_pct=round(worst[3], 3))
                if not dv["urgent"] and worst is not None and (
                        worst[0] < dl["urgent_frac"] or (now - dv["t"] >= dl["maker_wait_s"] and worst[0] < 1.0)):
                    dv["urgent"] = True
                    L.delever_taker_events += 1
                    log.error("DELEVERAGE going taker: %s %s %.2f%% to liquidation (T %.2f%%) after %.0f s",
                              worst[1].name, worst[2], worst[3], worst[4], now - dv["t"])
                    self.journal.write("delever_urgent", leg=worst[1].name, sym=worst[2], distance_pct=round(worst[3], 3),
                                       threshold_pct=round(worst[4], 3))
                return
        if worst is None or worst[0] >= 1.0:
            self._delever_last_ratio = 1e9               # recovered: the next breach is judged afresh
            return
        # (13 Dec audit 6, noted-2: due(), so a backward clock step does not hold off a new breach for the step)
        if not due(now, self._delever_at, dl["recheck_s"]) and (
                worst[0] >= dl["urgent_frac"] or worst[0] >= self._delever_last_ratio - 1e-9):
            return     # let the venue re-price margin; urgent only on a reading that got worse since (audit 6)
        # (floored: a position of exactly one minimum order, left by a float sum, must not read as under it)
        if not any(self.tx.specs[s].floor_sz(abs(self.tx.exchange.pos_units(s))) * (self.tx.mid(s) or 0.0)
                   >= self._trim_min_usd(s) for s in self.markets):
            if due(now, self._delever_at, 600):          # nothing big enough to trade: say so every 10 min
                self._delever_at = now
                log.error("DELEVERAGE: %s %s %.2f%% to liquidation < T %.2f%% but every position is under a "
                          "minimum order: nothing to trim", worst[1].name, worst[2], worst[3], worst[4])
            return
        r = self._trim_factor()
        _, leg, sym, ld, t = worst
        why = f"delever x{r:.2f}: {leg.name} {sym} {ld:.2f}% to liquidation < T {t:.2f}%"
        self._apply_trim(r, why, now)
        urgent = worst[0] < dl["urgent_frac"]
        self.delever = {"t": now, "r": r, "urgent": urgent, "cost0": self._cost_so_far(),
                        "usd0": self.leg_gross(self.tx)}
        L.delever_events += 1
        if urgent:
            L.delever_taker_events += 1
        log.error("DELEVERAGE: %s; trimming both legs of every market to x%.2f (%s)", why, r,
                  "IOCs now" if urgent else "maker orders first")
        self.journal.write("delever", leg=leg.name, sym=sym, distance_pct=round(ld, 3), threshold_pct=round(t, 3),
                           factor=round(r, 4), urgent=urgent, move_1h_pct=self.moves.range_pct(sym),
                           plans={s: p.__dict__ for s, p in self.plans.items()})
        self.save_state()

    def _trim_factor(self) -> float:
        """r = min over legs and held markets of equity / (notional x T' + maint), maint implied by the venue's own
        distance; at most 0.95 (a trim is at least 5%). A leg whose equity reads None or <= 0 is skipped and reported:
        a bad reading must not flatten the pair (audit 5, L8)."""
        dl = self.d["deleverage"]
        r = 1.0
        for leg in (self.tx, self.hl):
            eq = leg.equity()
            # 13 Dec audit, risk-1: every held market is cut by the same k, so the leg's distance after the cut is
            # (eq - k x maint) / (k x the leg's gross): solved with the gross, not this market's notional alone (the
            # same number with one market held)
            gross = leg.gross(self.markets)
            # 13 Dec audit 5, csafe-1: the paper venues cap a distance at 100%. A small market on a well-funded leg
            # reads the cap, which implies a maintenance of nearly the whole equity, and solved against the leg's
            # gross that over-cut every market. With two or more held, a capped reading is left out while another
            # market of the leg reads under the cap; when every one reads it, the maintenance comes from the configured
            # rates (as leg_liq_pct's fallback). One market held: as before (its capped term is >= 1 and cuts nothing)
            read = {s: leg.exchange.liq_distance_pct(s) for s in self.markets
                    if leg.exchange.pos_units(s) and leg.mid(s)}
            read = {s: ld for s, ld in read.items() if ld is not None}
            several, uncapped = len(read) >= 2, any(ld < 99.9 for ld in read.values())
            for s in self.markets:
                u, mid, ld = leg.exchange.pos_units(s), leg.mid(s), read.get(s)
                if not u or not mid or ld is None:
                    continue
                if eq is None or eq <= 0:
                    log.critical("deleverage: %s equity reads %s with %s held: that leg is left out of the trim "
                                 "factor; check the venue", leg.name, eq, s)
                    continue
                n = abs(u) * mid
                if several and ld >= 99.9:
                    if uncapped:
                        continue
                    maint = sum(abs(leg.exchange.pos_units(k)) * leg.mid(k) * leg.mmr.get(k, 0.012) for k in read)
                else:
                    maint = max(0.0, eq - ld / 100.0 * n)
                tgt = self.threshold_pct(s) * dl["target_headroom"] / 100.0
                r = min(r, eq / (max(gross, n) * tgt + maint))
        return max(0.0, min(r, 0.95))

    def _trim_min_usd(self, sym: str) -> float:
        # both at the primary's mid, the price its callers value TxFlow units at (12 Dec audit, hedge-4: the hedge's
        # min_base is no longer padded, so it is compared in units)
        mid = self.tx.mid(sym)
        return max(self.min_usd(self.tx, sym, mid), self.min_usd(self.hl, sym, mid))

    def _trim_left_usd(self, sym: str) -> float:
        """TxFlow notional still above the plan (0 when at or under it). A plan on the other side of the position (a
        turn, which a trim now leaves alone: 12 Dec audit, risk-1) keeps none of it."""
        mid = self.tx.mid(sym) or 0.0
        u, p = self.tx.exchange.pos_units(sym), self.plans[sym].units
        keep = abs(p) if sgn(p) == sgn(u) else 0.0
        # floored to the step, the size an order could carry (12 Dec review C, hedge-4: a cut of exactly one minimum
        # order read a float hair under _trim_min_usd, so the deleverage was journalled done with nothing traded)
        return self.tx.specs[sym].floor_sz(max(0.0, abs(u) - keep)) * mid

    def _trimmable(self, sym: str) -> bool:
        """A plan a deleverage trim may lower: held, not exiting, and on the position's own side (12 Dec audit,
        risk-1). One rule for _apply_trim and _delever_guard's "deeper" test, so the two cannot drift apart."""
        u, p = self.tx.exchange.pos_units(sym), self.plans[sym]
        return bool(u) and p.dir != 0 and p.units != 0 and sgn(p.units) == sgn(u)

    def _apply_trim(self, r: float, why: str, now: float) -> int:
        """Every held market's plan to |TxFlow position| x r. Each cut is at least one venue-minimum order, and a
        remainder smaller than one is closed too: a trim that no order can carry out never stalls (audit 5, M3).
        A trim only ever LOWERS a target on the position's own side (12 Dec audit, risk-1/2): a plan that is exiting,
        turning to the other side, or already at or under the trimmed size is left as it is. Returns how many plans
        it changed."""
        n = 0
        for s in self.markets:
            u = self.tx.exchange.pos_units(s)
            mid = self.tx.mid(s) or 0.0
            if not u or not mid:
                continue
            if not self._trimmable(s):
                continue     # risk-1: rebuilding it from the position re-opened (and re-dated) what was being closed
            p = self.plans[s]
            step = self.tx.specs[s].step
            mn = math.ceil(self._trim_min_usd(s) / mid / step - 1e-9) * step   # whole TxFlow steps, rounded UP
            keep = abs(u) * r
            if abs(u) - keep < mn:
                keep = max(0.0, abs(u) - mn)
            # 12 Dec audit 2, combo-3: whole pair steps, rounded DOWN (a bigger cut, so still at least mn). The maker
            # trim lands on the grid through grid_slice; the urgent one unwinds exactly u - keep, which left the
            # primary between two pair steps and the hedge a fraction larger, for good
            g = self.pair_step(s)
            keep = self.tx.specs[s].floor_sz(math.floor(keep / g + 1e-7) * g)
            if self.tx.specs[s].floor_sz(keep) * mid < self._trim_min_usd(s):   # (floored, as _execute sizes it)
                keep = 0.0
            if abs(p.units) <= keep + step / 2:
                continue     # risk-2: a cut still being carried out must not be raised back up (changed_at kept)
            # 13 Dec audit, risk-6: changed_at is kept (a risk trim is no decision about the direction: re-dated, it
            # held back the next turn for the whole min hold). The date it used to set only kept the planner from
            # sizing the market back up for min_hold_h after the trim; trimmed_at does that now (Planner.plan)
            self.plans[s] = MarketPlan(p.dir or sgn(u), keep * mid, sgn(u) * keep, p.changed_at)
            self.trimmed_at[s] = now
            self.why[s] = why
            n += 1
        return n

    def _cost_so_far(self) -> float:
        L = self.ledger
        return L.tx_fees + L.hl_fees + L.legging_cost

    def _collateral_guard(self, now: float) -> None:
        """COLLATERAL-IMBALANCE ALERT: one leg's free margin under collateral.low_free_pct while the other's is over
        high_free_pct. Says how much to move where (the amount that evens out both legs' free margin); the bot never
        moves funds. Shown in `status`, the monitor (tools/dn_status.py) and the log."""
        c = self.d["collateral"]
        if self.trusted_equity() is None:
            # a venue down, or a held market whose book is missing, crossed or stale. Without a mark the position reads
            # as worth nothing and the leg's free margin as 100%: the alert cleared for one reading and came back the
            # next, or named a whole account's equity as the amount to move ("$255", paper 3 Dec). The alert in force
            # stays as it is until the marks are back
            return
        if any(self.naked_usd(s) > self.tol(s) or self.hedge_busy(s) or self.tx_unsettled(s) for s in self.markets):
            # 13 Dec audit 5, sim-1: a fill whose hedge has not landed yet (half a second) makes the legs' sizes, and
            # so their free margins, differ: that is legging, not collateral drift, and it asked the owner to move
            # money. The alert stays as it is; the next reading with the legs matched decides
            return
        legs = {}
        for leg in (self.tx, self.hl):
            eq, f = leg.equity(), self.free_pct(leg)
            if eq is None or f is None:
                return
            legs[leg.name] = (leg, eq, f, leg.gross(self.markets) / self.lev[leg.name])
        alert = None
        for lo, hi in ((TX, HEDGE), (HEDGE, TX)):
            (l_leg, l_eq, l_f, l_im), (h_leg, h_eq, h_f, h_im) = legs[lo], legs[hi]
            on = self.collateral is not None and self.collateral["to"] == self.leg_label(l_leg)
            band = 2.0 if on else 0.0                    # hysteresis: an active alert clears 2 points past its bar
            if l_f < c["low_free_pct"] + band and h_f > c["high_free_pct"] - band:
                # free% equal on both after moving t: l_im / (l_eq + t) = h_im / (h_eq - t)
                t = (l_im * h_eq - h_im * l_eq) / (l_im + h_im) if l_im + h_im > 0 else (h_eq - l_eq) / 2
                alert = {"from": self.leg_label(h_leg), "to": self.leg_label(l_leg),
                         "usd": max(5.0, round(t / 5.0) * 5.0),
                         "free_pct": {TX: round(legs[TX][2], 1), HEDGE: round(legs[HEDGE][2], 1)}}
        if alert is None:
            if self.collateral is not None:
                log.warning("collateral back in balance (free margin txflow %.0f%%, hedge %.0f%%)",
                            legs[TX][2], legs[HEDGE][2])
                self.journal.write("collateral_ok", free_pct={TX: round(legs[TX][2], 1), HEDGE: round(legs[HEDGE][2], 1)})
                self.collateral = None
            return
        new = self.collateral is None or self.collateral["to"] != alert["to"]
        if new or now - self._collateral_said >= c["alert_every_min"] * 60:
            self._collateral_said = now
            log.warning("COLLATERAL: free margin txflow %.0f%%, hedge %.0f%%: move about $%.0f from %s to %s. Transfers "
                        "are manual: `rebase -%.0f` before sending, `rebase +%.0f` once it arrives",
                        legs[TX][2], legs[HEDGE][2], alert["usd"], alert["from"], alert["to"], alert["usd"],
                        alert["usd"])
            self.journal.write("collateral_alert", **alert)
        self.collateral = alert

    # ------------------------------------------------------------------ paper collateral (simulation only)
    def paper_move(self, usd: float | None, to: str, minutes: float = 0.0) -> str:
        """Console `paper-transfer <USD> to primary|hedge [<minutes>]`, PAPER ONLY: simulated collateral goes from one
        paper account to the other, as the owner would move money after a COLLATERAL alert. It changes two numbers
        inside this process and sends nothing anywhere. On testnet and live it refuses: the bot never moves funds
        and holds no key that could (tests/test_dn_lighter.py checks the source for any such call).

        minutes 0: at once; the pair's equity never changes. minutes > 0: the money leaves now and arrives that much
        later, as real money does, and until then the pair's equity reads lower by the amount. The daily-loss limit
        would take that for a loss and flatten both legs, so this form wants the real procedure first: `kill`, then
        `rebase -<USD>`; once it has arrived `rebase +<USD>`, then `resume`. Not modelled: what the real route
        between the two accounts costs, and whether the venue lets unrealised profit leave an account."""
        from ..paper import PaperExchange
        dst = {"primary": self.tx, "hedge": self.hl}.get(to)
        if dst is None or usd is None or not math.isfinite(usd) or usd <= 0 or not math.isfinite(minutes) \
                or not 0 <= minutes <= 24 * 60:
            return "usage: paper-transfer <USD> to primary|hedge [<minutes on the way, 0 to 1440>]"
        src = self.hl if dst is self.tx else self.tx
        if self.mode != "paper" or not all(l.paper and isinstance(l.exchange, PaperExchange) for l in (src, dst)):
            return ("refused: paper only. The bot never moves funds: with real money YOU move it (`kill`, `rebase -X` "
                    "before sending, `rebase +X` once it arrived, `resume`)")
        if self._paper_transit:
            at, name, on_way = self._paper_transit[0]
            where = self.leg_label(self.tx if name == TX else self.hl)
            return (f"refused: ${on_way:,.2f} is still on its way to {where} "
                    f"({max(at - self.clock(), 0) / 60:.0f} min left)")
        if self.trusted_equity() is None:
            return ("refused: a venue is down or a held market has no fresh book, so the accounts cannot be read: "
                    "try again")
        eq, need = src.equity(), src.gross(self.markets) / self.lev[src.name]
        if usd > eq - need + 1e-9:
            return (f"refused: {self.leg_label(src)} has ${eq:,.2f}, of which ${need:,.2f} is margin for its position "
                    f"at {self.lev[src.name]:g}x: at most ${max(eq - need, 0.0):,.2f} can leave it")
        pr = self.pair_risk
        if minutes > 0:
            if not pr.paused:
                return (f"refused: money on its way reads as a loss. Do it as with real money: `kill`, then "
                        f"`rebase -{usd:g}`, then this command")
            pnl, limit = pr.day_pnl(self.pair_equity()), float(pr.p["daily_loss_usd"])
            if pnl is None:
                return "refused: the day's start equity is not set yet: try again in a moment"
            if pnl - usd <= -limit:
                return (f"refused: with ${usd:,.2f} on its way the pair's day P&L would read ${pnl - usd:+,.2f}, past "
                        f"the -${limit:,.2f} daily-loss limit, and the bot would flatten both legs: `rebase -{usd:g}` "
                        f"first, as with real money")
        before = {l.name: l.equity() for l in (self.tx, self.hl)}
        src.exchange.capital -= usd
        if minutes > 0:
            self._paper_transit.append((self.clock() + minutes * 60.0, dst.name, usd))
        else:
            dst.exchange.capital += usd
        after = {l.name: l.equity() for l in (self.tx, self.hl)}
        frm, dest = self.leg_label(src), self.leg_label(dst)
        log.warning("PAPER: $%.2f from %s to %s%s (equity txflow %.2f -> %.2f, hedge %.2f -> %.2f)", usd, frm, dest,
                    f", arriving in {minutes:g} min" if minutes > 0 else "", before[TX], after[TX], before[HEDGE],
                    after[HEDGE])
        self.journal.write("paper_transfer", usd=usd, minutes=minutes, equity_before=before, equity_after=after,
                           **{"from": frm, "to": dest})
        self._paper_dirty = True
        left = f"equity ${before[src.name]:,.2f} -> ${after[src.name]:,.2f}"
        if minutes > 0:
            return (f"paper: ${usd:,.2f} left {frm} ({left}) and reaches {dest} in {minutes:g} min. Until then the "
                    f"pair's equity reads ${usd:,.2f} lower. Once `status` shows it has arrived: `rebase +{usd:g}`, "
                    f"then `resume`")
        return (f"paper: ${usd:,.2f} moved from {frm} ({left}) to {dest} (${before[dst.name]:,.2f} -> "
                f"${after[dst.name]:,.2f}); the pair's total is unchanged. With real money it takes time and four "
                f"steps: `kill`, `rebase -{usd:g}` before sending, `rebase +{usd:g}` once it arrived, `resume`")

    def _paper_arrivals(self, now: float) -> None:
        """Paper only: collateral sent with a delay (paper_move) reaches its account."""
        for item in [x for x in self._paper_transit if now >= x[0]]:
            self._paper_transit.remove(item)
            _, name, usd = item
            leg = self.tx if name == TX else self.hl
            leg.exchange.capital += usd
            log.warning("PAPER: $%.2f arrived on %s (equity %s). With real money `rebase +%g` comes now, then `resume`",
                        usd, self.leg_label(leg), leg.equity(), usd)
            self.journal.write("paper_transfer_arrived", usd=usd, to=self.leg_label(leg),
                               equity={l.name: l.equity() for l in (self.tx, self.hl)})
            self._paper_dirty = True

    def _activity(self, now: float) -> None:
        """WEEKLY GENUINE-ACTIVITY FLOOR (dn.activity, off at weekly_usd 0). Paces TxFlow volume evenly over the
        epoch with carry-backed plan changes only, one slice per min_gap_h at most:
          rotate  a slice from the held market most over its carry weight to the paying market most under it;
          grow    a paying market into free room;
          relaxed (relax_entry_pct_h > 0, nothing held) the best carry, if it misses a round trip by at most that.
        A market that received a slice is not a donor for a day, and the reverse (no cycling). Nothing qualifies:
        the floor stays unmet and the journal says so. Hold-only (budget) stops it: its cost is in the budget."""
        a = self.d["activity"]
        W = float(a["weekly_usd"])
        if (W <= 0 or self.hold_only or self.delever or self.exit_all or self.flattening or self.urgent_flatten
                or self.pair_risk.halted() is not None or now - self.activity_at < a["min_gap_h"] * 3600):
            return
        L = self.ledger
        behind = W * min(1.0, (now - L.epoch) / (7 * 86400)) - L.tx_volume
        sl = float(a["slice_usd"])
        if behind < sl:
            return
        mids = {s: self.tx.mid(s) for s in self.markets if self.tx.mid(s)}
        total = self.total_target_usd()
        hold_h = turnover(self.cfg)["min_hold_h"] * 3600
        recent = self._act_last
        dirs, nets = {}, {}
        for s in self.markets:
            c, p = self.fb.carry(s), self.plans[s]
            if c is None or s not in mids or s in self.disabled:
                continue
            d = p.dir or (1 if c >= 0 else -1)
            nets[s] = self.planner.net_rate(c * d)
            if p.dir or (nets[s] >= 0 and self.planner.decide(s, p, self.fb, now)[1] == "enter"):   # re-entry cooldown
                dirs[s] = d
        held = sum(p.usd for p in self.plans.values() if p.dir)
        w = self.planner.weights({s: d for s, d in dirs.items() if nets.get(s, -1) >= 0 or self.plans[s].dir}, self.fb)
        caps = self.depth_caps()
        gap = {s: total * w.get(s, 0.0) - self.plans[s].usd for s in dirs}
        donors = [s for s in dirs if self.plans[s].dir and -gap[s] >= sl and now - self.plans[s].changed_at >= hold_h
                  and not (recent.get(s, ("", -1e18))[0] == "in" and now - recent[s][1] < 86400)]
        takers = [s for s in dirs if nets.get(s, -1) >= 0 and gap[s] >= sl and self.plans[s].usd + sl <= caps.get(s, math.inf)
                  and not (recent.get(s, ("", -1e18))[0] == "out" and now - recent[s][1] < 86400)]
        move = None
        if takers:
            to = max(takers, key=lambda s: gap[s])
            frm = max((s for s in donors if s != to), key=lambda s: -gap[s], default=None)
            if frm is not None:
                move = ("rotate", frm, to, min(sl, -gap[frm], gap[to]))
            elif total - held >= sl:
                move = ("grow", None, to, min(sl, gap[to], total - held))
        if move is None and a["relax_entry_pct_h"] > 0 and held <= 0 and nets:
            best = max(nets, key=lambda s: nets[s])
            if nets[best] >= -float(a["relax_entry_pct_h"]) and total >= sl:
                c = self.fb.carry(best)
                move = ("relaxed", None, best, sl)
                dirs[best] = 1 if c >= 0 else -1
        if move is None:
            if now - self._activity_short_said >= 6 * 3600:
                self._activity_short_said = now
                log.warning("activity floor: $%.0f behind schedule ($%.0f/week) and no carry-backed trade available",
                            behind, W)
                self.journal.write("activity_short", behind_usd=round(behind, 2), weekly_usd=W,
                                   nets={s: round(v, 6) for s, v in nets.items()})
            return
        kind, frm, to, usd = move
        if usd < self.d["hedge"]["min_usd"]:
            return
        why = (f"activity-floor {kind}: ${usd:.0f} {'from ' + frm + ' ' if frm else ''}to {to} "
               f"(net carry {nets.get(to, 0):+.5f}%/h{'' if not frm else f' vs {nets.get(frm, 0):+.5f}'}; "
               f"${behind:.0f} behind the ${W:.0f}/week floor)")
        if frm is not None:
            p = self.plans[frm]
            keep = max(p.usd - usd, 0.0)
            self.plans[frm] = MarketPlan(p.dir, keep, p.dir * keep / mids[frm], now)
            self.why[frm] = why
        p = self.plans[to]
        d = p.dir or dirs[to]
        grow = p.usd + usd
        self.plans[to] = MarketPlan(d, grow, d * grow / mids[to], now)
        self.why[to] = why
        self._act_last = {**recent, to: ("in", now), **({frm: ("out", now)} if frm else {})}
        self.activity_at = now
        L.activity_trades += 1
        log.info(why)
        self.journal.write("activity", move=kind, frm=frm, to=to, usd=round(usd, 2), behind_usd=round(behind, 2),
                           why=why)
        self.save_state()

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
        parts = [f"dn-{self.mode} {self.tx.venue}+{self.hl.venue}"]
        f2 = lambda x: "-" if x is None else f"{x:.1f}"                     # noqa: E731
        for s in self.markets:
            t, g = self.tx.exchange.pos_units(s), self.hl.exchange.pos_units(s)
            c = self.fb.carry(s)
            b = self.basis.last.get(s)
            p = self.plans[s]
            parts.append(f"{s} tx {t:+.4f} hl {g:+.4f} naked ${self.naked_usd(s):.0f} tgt "
                         f"{'L' if p.dir > 0 else 'S' if p.dir < 0 else '-'}${p.usd:.0f} "
                         f"carry {'' if c is None else f'{c:+.5f}'}%/h basis "
                         f"{'' if b is None else f'{b:+.1f}'} liq {f2(self.tx.exchange.liq_distance_pct(s))}/"
                         f"{f2(self.hl.exchange.liq_distance_pct(s))}% T {self.threshold_pct(s):.1f}%")
        eq_t, eq_h = self.tx.equity(), self.hl.equity()
        day = self.pair_risk.day_pnl(self.pair_equity())
        L = self.ledger
        lev = lambda leg, eq: "-" if not eq else f"{leg.gross(self.markets) / eq:.1f}/{self.lev[leg.name]:g}x"  # noqa: E731
        parts.append(f"eq tx {eq_t if eq_t is None else round(eq_t, 2)} hl {eq_h if eq_h is None else round(eq_h, 2)} "
                     f"day {day if day is None else round(day, 2)} lev tx {lev(self.tx, eq_t)} hl {lev(self.hl, eq_h)}"
                     + (f" req {self.hl.limiter.used()}/{self.hl.limiter.limit}" if self.hl.limiter else ""))
        parts.append(f"epoch pnl ${L.pnl_usd:+.2f} funding ${L.funding_tx + L.funding_hl:+.2f} fees "
                     f"${L.tx_fees + L.hl_fees:.2f} legging ${L.legging_cost:.2f} edge ${L.maker_edge_usd:+.2f} vol "
                     f"${L.tx_volume:,.0f}/{L.hl_volume:,.0f} avgOI ${L.oi_usd_h / L.hours if L.hours else 0:,.0f}/"
                     f"{L.hl_oi_usd_h / L.hours if L.hours else 0:,.0f} taker-hedge ${L.taker_hedge_usd:,.0f} "
                     f"delever {L.delever_events}/{L.delever_taker_events} ${L.delever_cost_usd:.2f}")
        if self.settle_on:                               # hours: boosted / wrong direction / no gap / flat
            parts.append(f"boost h {L.boosted_h:.0f}/{L.wrong_h:.0f}/{L.nogap_h:.0f}/{L.flat_h:.0f}")
        if self.same_book:                               # not in the legs' own veto counters: refused before the gate
            parts.append(f"cross-account vetoes {self.cross_vetoes}")
        if self.hold_only:
            parts.append(f"HOLD-ONLY ({self.hold_only.get('reason')})")
        if self.delever:
            parts.append(f"DELEVER x{self.delever['r']:.2f}{' TAKER' if self.delever['urgent'] else ''}")
        adv = self.advice()
        if adv is not None:
            parts.append(f"EVENT {getattr(adv.event, 'name', '?')} in {max(adv.starts_in_s, 0) / 60:.0f} min: new risk "
                         f"<= x{adv.leverage_scale:g} leverage, trims at T/{adv.adl_scale:g}")
        if self.collateral:
            c = self.collateral
            parts.append(f"COLLATERAL: move ~${c['usd']:.0f} {c['from']} -> {c['to']} (free % {c['free_pct']})")
        for at, name, usd in self._paper_transit:
            parts.append(f"PAPER ${usd:.0f} on its way to {self.leg_label(self.tx if name == TX else self.hl)}, "
                         f"{max(at - self.clock(), 0.0) / 60:.0f} min left")
        # 13 Dec audit 6, rev2-4: a held market's one-sided hedge book holds its exits ("hedge-no-book") with no end;
        # before c9979b1 it read "down:hedge" here. Before the halt part, which stays last
        for s in self.markets:
            if (self.tx.exchange.pos_units(s) or self.hl.exchange.pos_units(s)) and self.hl.book(s).mid is None:
                parts.append(f"{s} hedge book one-sided: exits wait")
        # 13 Dec audit 5, cstate-2: a leg's rate halt (kept across a restart until `resume`) is not the pair's halt:
        # said after "halt no", so a pair that opens nothing on that leg does not read healthy (display only)
        rate = "".join(f"; {l.name} RATE HALT ({l.risk.rate_halt}, `resume` clears it)" for l in (self.tx, self.hl)
                       if l.risk.rate_halt) if not h else ""
        parts.append(f"halt {h[0] if h else 'no'}{rate}{' STOP' if self.stopped else ''}"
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
        pl = self.planner
        if pl.boost_on:
            rows.append(f"fixed directions (dn.boost): enter at a carry of {pl.boost_min:+.5f}%/h or better in the "
                        f"given direction, leave below {pl.boost_exit_level():+.5f}%/h")
        if self.gap_auto is not None:
            rows.append(f"hourly rule (dn.boost.auto): each direction follows the settled funding gap of the last "
                        f"{self.gap_auto[0]} h and turns when the other one leads by more than {self.gap_auto[1]} h")
        L = self.ledger
        if self.settle_on and L.boosted_h + L.wrong_h + L.nogap_h + L.flat_h:
            rows.append(f"hours this epoch: boosted {L.boosted_h:.0f}, wrong direction {L.wrong_h:.0f}, no gap "
                        f"{L.nogap_h:.0f}, flat {L.flat_h:.0f}; hedge smaller than the position {L.underhedged_h:.0f}")
        for s in self.markets:
            p = self.plans[s]
            c, tf, hf = self.fb.carry(s), self.fb.get(TX, s), self.fb.get(HEDGE, s)
            age_h = (self.clock() - p.changed_at) / 3600 if p.changed_at else None
            net = None if c is None else self.planner.net_rate(abs(c))
            if pl.boost_on:
                b = pl.boost.get(s, 0)
                how = ""
                if self.gap_auto is not None and s in pl.boost:
                    at = self.gap_hour.get(s)
                    how = (" (set on the console)" if s in self.boost_manual else " (no settled funding read yet)"
                           if at is None else f" (lead {self.gap_lead.get(s, 0):+d} h at "
                                              f"{time.strftime('%H:%M', time.localtime(at))})")
                rows.append(f"  {s}: given direction {'LONG' if b > 0 else 'SHORT' if b < 0 else 'none (not held)'}"
                            f"{' primary' if b else ''}{how}; carry in it "
                            f"{'-' if c is None or not b else f'{c * b:+.5f}'}%/h")
            else:
                rows.append(f"  {s}: net carry after a round trip {'-' if net is None else f'{net:+.5f}'}%/h; "
                            f"exit below {self.planner.exit_threshold():+.5f}%/h")
            rows.append(f"  {s}: {'long' if p.dir > 0 else 'short' if p.dir < 0 else 'none'} TxFlow ${p.usd:,.0f} "
                        f"({p.units:+.5f} u), held {'-' if age_h is None else f'{age_h:.1f} h'}; funding %/h tx "
                        f"{tf} hl {hf} carry ema {c}; basis {self.basis.last.get(s)} ema {self.basis.ema.get(s)}")
        return "\n".join(rows)
