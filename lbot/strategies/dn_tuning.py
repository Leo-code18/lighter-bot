"""Loop 1 of the self-improving design: the script tunes its own COSTS, inside hard bounds.

Objective: cost per $ of TxFlow volume (TxFlow fee + Hyperliquid fee + legging: the hedge price against the
TxFlow fills it covers, at the basis EMA), measured from every hedged fill; and trading cost per $ of
notional held per hour, per market.

| Knob | Rule | Bounds |
|---|---|---|
| entry.offset_ticks  | damped hill-climb on cost per $ volume; >= min_samples hedged fills per step, x1.5 after each reversal; a step is kept only if cheaper by more than max(min_improve_bps, 2 x the standard error of the difference); an arm whose median fill wait exceeds max_fill_wait_s is rejected | -1 .. 3 ticks |
| hedge.slip_bps      | calibrated: 2 x p95 adverse hedge slippage + 1, one step per evaluation, >= 20 hedges | 3 .. 15 bps |
| legging.max_s       | calibrated: 4 x p95 time from TxFlow fill to hedged, one step per evaluation, >= 20 hedges; it can only TIGHTEN (never above the config value) | 5 (maker-first: maker_wait_s + 5) .. config |
| market cost rate    | measured (fees + legging) / ($ held x hours) per market over the window, in minute buckets; the planner subtracts each market's rate MINUS the average of the markets with data, so it only shifts weight between markets | 0 .. 0.01 %/h |

It can NEVER touch anything else: risk limits, leverage, notional and size caps, allocation min/max weights,
holding-time floors and rebalance cadence, carry/flip rules, the market list, legging tolerance, live flags,
accounts. KNOBS is the complete allowlist; set() refuses any other key (tests/test_dn_tuning.py).
Every change is journaled with its reason; `revert-tuning` restores the config's values in one command.
"""
from __future__ import annotations

import json
import logging
import math
import statistics
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..risk import atomic_write

log = logging.getLogger("lbot.dn.tune")


@dataclass(frozen=True)
class Knob:
    path: tuple[str, str]           # under cfg["dn"]
    lo: float
    hi: float
    step: float
    rule: str


KNOBS: dict[str, Knob] = {
    "entry.offset_ticks": Knob(("entry", "offset_ticks"), -1, 3, 1, "hill-climb"),
    "hedge.slip_bps": Knob(("hedge", "slip_bps"), 3.0, 15.0, 1.0, "calibrate"),
    "legging.max_s": Knob(("legging", "max_s"), 5.0, 30.0, 1.0, "calibrate"),
}
MAX_COST_RATE_PCT_H = 0.01
TIGHTEN_ONLY = {"legging.max_s"}           # a longer naked-leg allowance is more risk: never above the config value


def clamp(v: float, k: Knob) -> float:
    return min(k.hi, max(k.lo, v))


def p95(xs: list[float]) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(math.ceil(0.95 * len(s))) - 1)]


@dataclass
class Sample:
    t: float
    sym: str
    notional: float
    cost_usd: float
    delay_s: float           # TxFlow fill -> hedged
    slip_bps: float | None   # hedge fill vs the Hyperliquid touch when it was sent (+ = worse)
    wait_s: float | None     # TxFlow order placed -> filled
    arm: float               # entry.offset_ticks in force at the TxFlow fill

    @property
    def cost_bps(self) -> float:
        return self.cost_usd / self.notional * 1e4 if self.notional > 0 else 0.0


class Tuner:
    def __init__(self, dn: dict, *, enabled: bool, clock: Callable[[], float] = time.time,
                 journal=None, state_path: Path | None = None):
        t = dn.get("tuning") or {}
        self.dn = dn
        self.enabled = enabled
        self.clock = clock
        self.journal = journal
        self.state_path = state_path
        self.min_samples = int(t.get("min_samples", 30))
        self.max_samples = int(t.get("max_samples", 120))
        self.min_improve_bps = float(t.get("min_improve_bps", 0.3))
        self.max_fill_wait_s = float(t.get("max_fill_wait_s", 900.0))
        self.window_h = float(t.get("window_h", 72.0))
        self.eval_s = float(t.get("eval_s", 60.0))
        self.base = {name: self._get(name) for name in KNOBS}               # the config values (revert target)
        self.overrides: dict[str, float] = {}
        self.history: list[dict] = []
        self.samples: deque[Sample] = deque(maxlen=2000)
        self.held: dict[str, deque] = {}                                    # sym -> (t, usd_hours)
        self._last_eval = 0.0
        self._reset_climb()
        self._load()

    # ------------------------------------------------------------------ knob access (the allowlist)
    def _get(self, name: str) -> float:
        a, b = KNOBS[name].path
        return self.dn[a][b]

    def bounds(self, name: str) -> tuple[float, float]:
        k = KNOBS[name]
        lo = k.lo
        if name == "legging.max_s" and self.dn["hedge"].get("mode") == "maker_first":
            lo = max(lo, float(self.dn["hedge"]["maker_wait_s"]) + 5.0)   # room for the IOC after the maker wait
        hi = min(k.hi, self.base[name]) if name in TIGHTEN_ONLY else k.hi
        return lo, max(lo, hi)

    def set(self, name: str, value: float, reason: str) -> bool:
        if name not in KNOBS:
            raise KeyError(f"{name} is not tunable (allowlist: {sorted(KNOBS)})")
        lo, hi = self.bounds(name)
        v = min(hi, max(lo, value))
        if isinstance(self.base[name], int) and not isinstance(self.base[name], bool):
            v = int(round(v))
        old = self._get(name)
        if v == old:
            return False
        a, b = KNOBS[name].path
        self.dn[a][b] = v
        if v == self.base[name]:
            self.overrides.pop(name, None)
        else:
            self.overrides[name] = v
        rec = {"t": round(self.clock(), 1), "knob": name, "from": old, "to": v, "reason": reason}
        self.history.append(rec)
        self.history = self.history[-200:]
        log.warning("TUNING %s %s -> %s (%s)", name, old, v, reason)
        if self.journal is not None:
            self.journal.write("tune", **rec)
        self._save()
        return True

    def revert(self, reason: str = "console revert-tuning") -> str:
        changed = []
        for name, v in self.base.items():
            a, b = KNOBS[name].path
            if self.dn[a][b] != v:
                changed.append(f"{name} {self.dn[a][b]} -> {v}")
                self.dn[a][b] = v
        self.overrides.clear()
        self._reset_climb()
        rec = {"t": round(self.clock(), 1), "knob": "*", "from": None, "to": "config", "reason": reason}
        self.history.append(rec)
        if self.journal is not None:
            self.journal.write("tune_revert", changed=changed, reason=reason)
        self._save()
        log.warning("TUNING reverted to the config's values: %s", changed or "nothing was tuned")
        return "reverted to config values: " + (", ".join(changed) if changed else "nothing was tuned")

    # ------------------------------------------------------------------ measurements
    def observe(self, s: Sample) -> None:
        self.samples.append(s)

    def observe_held(self, sym: str, usd: float, dt_h: float) -> None:
        if usd > 0 and dt_h > 0:
            # one bucket per minute, so the window really covers window_h whatever the tick rate (audit-2 N7)
            q = self.held.setdefault(sym, deque(maxlen=int(self.window_h * 60) + 10))
            minute = int(self.clock() // 60) * 60.0
            if q and q[-1][0] == minute:
                q[-1] = (minute, q[-1][1] + usd * dt_h)
            else:
                q.append((minute, usd * dt_h))

    def _window(self, xs, t_of):
        cut = self.clock() - self.window_h * 3600
        return [x for x in xs if t_of(x) >= cut]

    def cost_rate(self, sym: str) -> float | None:
        """Trading cost per $ held per hour on this market, in %/h, over the window; None until enough data."""
        ss = self._window([s for s in self.samples if s.sym == sym], lambda s: s.t)
        hh = self._window(self.held.get(sym, []), lambda x: x[0])
        usd_h = sum(x[1] for x in hh)
        if len(ss) < 10 or usd_h < 24 * 100:            # at least 10 hedged fills and 2,400 $-hours
            return None
        return min(MAX_COST_RATE_PCT_H, max(0.0, sum(s.cost_usd for s in ss) / usd_h * 100.0))

    def cost_adjustments(self, markets: list[str]) -> dict[str, float]:
        """Planner input: each market's cost rate minus the average over the markets that have enough data, so
        the adjustment moves weight from expensive to cheap markets without pushing every score below zero."""
        rates = {s: self.cost_rate(s) for s in markets}
        have = [r for r in rates.values() if r is not None]        # a measured zero counts (audit-3 L4)
        if len(have) < 2:
            return {s: 0.0 for s in markets}
        mean = sum(have) / len(have)
        return {s: (r - mean if r is not None else 0.0) for s, r in rates.items()}

    # ------------------------------------------------------------------ the loop
    def step(self) -> list[str]:
        """Called every tick; evaluates every eval_s. Returns the changes made (for the status line)."""
        now = self.clock()
        if not self.enabled or now - self._last_eval < self.eval_s:
            return []
        self._last_eval = now
        out = []
        out += self._climb_offset()
        out += self._calibrate("hedge.slip_bps", [s.slip_bps for s in self.samples if s.slip_bps is not None],
                               lambda xs: 2 * p95(xs) + 1.0, "2 x p95 adverse hedge slippage + 1 bps")
        out += self._calibrate("legging.max_s", [s.delay_s for s in self.samples],
                               lambda xs: 4 * p95(xs), "4 x p95 time from TxFlow fill to hedged")
        return out

    def _calibrate(self, name: str, xs: list, target_fn, why: str) -> list[str]:
        xs = [x for x in xs if x is not None][-200:]
        if len(xs) < 20:
            return []
        k = KNOBS[name]
        lo, hi = self.bounds(name)
        target = min(hi, max(lo, target_fn(xs)))
        cur = self._get(name)
        if abs(target - cur) < k.step:
            return []
        new = cur + k.step * (1 if target > cur else -1)                    # one step per evaluation
        return [name] if self.set(name, new, f"{why}: target {target:.2f} from {len(xs)} hedges") else []

    # damped hill-climb on entry.offset_ticks -----------------------------------------------------
    # Two phases. "best": sit on the best arm until it has `need` fresh hedged fills (re-measured every time,
    # markets change). "trial": move one step in `dir` and collect `need` fills there. A trial that is cheaper
    # by more than max(min_improve_bps, its standard error) becomes the best and the climb continues that way;
    # otherwise the climb goes back, turns around, and needs 1.5x more fills next time (damping, capped).
    def _reset_climb(self) -> None:
        self.climb = {"phase": "best", "best": None, "best_cost": None, "best_se": 0.0, "dir": 1,
                      "need": self.min_samples, "since": self.clock(), "reversals": 0}

    def _climb_offset(self) -> list[str]:
        name = "entry.offset_ticks"
        k = KNOBS[name]
        c = self.climb
        arm = self._get(name)
        if c["best"] is None:
            c["best"] = arm
        ss = [s for s in self.samples if s.arm == arm and s.t >= c["since"]]
        if c["phase"] == "trial":
            waits = [s.wait_s for s in ss if s.wait_s is not None]
            if len(waits) >= 5 and statistics.median(waits) > self.max_fill_wait_s:
                return self._back(name, f"median fill wait {statistics.median(waits):.0f} s > "
                                        f"{self.max_fill_wait_s:.0f} s at offset {arm}")
        if len(ss) < c["need"]:
            return []
        costs = [s.cost_bps for s in ss[-c["need"]:]]
        m = statistics.mean(costs)
        se = statistics.stdev(costs) / math.sqrt(len(costs)) if len(costs) > 1 else 0.0
        if c["phase"] == "best":
            c["best_cost"], c["best_se"] = m, se
            nxt = arm + c["dir"] * k.step
            if not k.lo <= nxt <= k.hi:
                c["dir"] = -c["dir"]
                nxt = arm + c["dir"] * k.step
            c["phase"] = "trial"
            return self._go(name, nxt, f"try offset {nxt}: offset {arm} costs {m:.2f} bps ({len(costs)} fills)")
        # keep a step only if it is cheaper beyond noise: 2 x the standard error of the DIFFERENCE (audit-2 N8)
        if m < c["best_cost"] - max(self.min_improve_bps, 2.0 * math.sqrt(se ** 2 + c.get("best_se", 0.0) ** 2)):
            c["best"], c["best_cost"] = arm, m
            nxt = arm + c["dir"] * k.step
            if k.lo <= nxt <= k.hi:
                return self._go(name, nxt, f"offset {arm} cheaper ({m:.2f} bps): continue to {nxt}")
            c["phase"] = "best"
            c["since"] = self.clock()
            return []
        return self._back(name, f"offset {arm} costs {m:.2f} bps, not below {c['best_cost']:.2f} at {c['best']}")

    def _back(self, name: str, reason: str) -> list[str]:
        c = self.climb
        c["dir"] = -c["dir"]
        c["reversals"] += 1
        c["need"] = min(self.max_samples, int(c["need"] * 1.5))
        c["phase"] = "best"
        return self._go(name, c["best"], f"{reason}: back to {c['best']}, next step needs {c['need']} fills")

    def _go(self, name: str, value: float, reason: str) -> list[str]:
        ok = self.set(name, value, reason)
        self.climb["since"] = self.clock()
        return [name] if ok else []

    # ------------------------------------------------------------------ persistence and display
    def _save(self) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            # 13 Dec audit, disk-2: flushed before the rename, a reader's momentary lock retried
            atomic_write(self.state_path, json.dumps({"overrides": self.overrides, "base": self.base,
                                                      "history": self.history, "climb": self.climb}))
        except OSError:
            log.exception("could not persist tuning state")

    def _load(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError("not an object")
        except (OSError, ValueError):
            log.error("tuning state %s unreadable: starting from the config's values", self.state_path)
            return
        self.history = list(d.get("history") or [])[-200:]
        if not self.enabled:
            return                                          # tuning off: the config's values rule (audit-2 N5)
        saved_base = d.get("base") or {}
        for name, v in (d.get("overrides") or {}).items():
            if name not in KNOBS:                           # anything else in the file is ignored, never applied
                continue
            if saved_base.get(name) != self.base[name]:
                log.warning("tuning override for %s dropped: the config value changed (%s -> %s)", name,
                            saved_base.get(name), self.base[name])
                continue
            try:
                lo, hi = self.bounds(name)
                val = float(v)
                if not math.isfinite(val):
                    raise ValueError("not finite")
                val = min(hi, max(lo, val))
                if isinstance(self.base[name], int) and not isinstance(self.base[name], bool):
                    val = int(round(val))
            except (TypeError, ValueError):
                log.error("tuning override for %s unreadable (%r): ignored", name, v)
                continue
            a, b = KNOBS[name].path
            self.dn[a][b] = val
            if val != self.base[name]:
                self.overrides[name] = val
        cl = d.get("climb") or {}
        if (isinstance(cl, dict) and cl.get("best") is not None
                and saved_base.get("entry.offset_ticks") == self.base["entry.offset_ticks"]):
            try:
                restored = {"phase": str(cl.get("phase", "best")), "best": int(cl["best"]),
                            "best_cost": None if cl.get("best_cost") is None else float(cl["best_cost"]),
                            "best_se": float(cl.get("best_se", 0.0)), "dir": 1 if int(cl.get("dir", 1)) > 0 else -1,
                            "need": max(self.min_samples, min(self.max_samples, int(cl.get("need", self.min_samples)))),
                            "reversals": int(cl.get("reversals", 0))}
                if restored["phase"] not in ("best", "trial"):
                    raise ValueError("phase")
                self.climb.update(restored)
                self.climb["since"] = self.clock()
            except (KeyError, TypeError, ValueError):
                log.error("tuning climb state unreadable: the climb starts over")

    def text(self) -> str:
        rows = [f"tuning {'ON' if self.enabled else 'OFF'}; samples {len(self.samples)}; climb {self.climb}"]
        for name, k in KNOBS.items():
            lo, hi = self.bounds(name)
            rows.append(f"  {name:<20} now {self._get(name)}  config {self.base[name]}  bounds [{lo}, {hi}]  ({k.rule})")
        for h in self.history[-8:]:
            rows.append(f"  {h}")
        return "\n".join(rows)
