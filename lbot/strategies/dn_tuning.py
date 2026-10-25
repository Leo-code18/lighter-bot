"""Loop 1 of the self-improving design: the script tunes its own COSTS, inside hard bounds.

Objective: cost per $ of TxFlow volume (TxFlow fee + Hyperliquid fee + legging: the hedge price against the
TxFlow fills it covers, at the basis EMA), measured from every hedged fill; and trading cost per $ of
notional held per hour, per market.

| Knob | Rule | Bounds |
|---|---|---|
| entry.offset_ticks  | damped hill-climb on cost per $ volume; >= min_samples hedged fills per step, x1.5 after each reversal; an arm whose median fill wait exceeds max_fill_wait_s is rejected | -1 .. 3 ticks |
| hedge.slip_bps      | calibrated: 2 x p95 adverse hedge slippage + 1, one step per evaluation, >= 20 hedges | 3 .. 15 bps |
| legging.max_s       | calibrated: 4 x p95 time from TxFlow fill to hedged, one step per evaluation, >= 20 hedges | 5 .. 15 s |
| market cost rate    | measured (fees + legging) / ($ held x hours) per market over the window; the planner subtracts it from the carry when weighting markets | 0 .. 0.01 %/h |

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
    "legging.max_s": Knob(("legging", "max_s"), 5.0, 15.0, 1.0, "calibrate"),
}
MAX_COST_RATE_PCT_H = 0.01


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
        self.min_samples = int(t.get("min_samples", 15))
        self.max_samples = int(t.get("max_samples", 60))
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

    def set(self, name: str, value: float, reason: str) -> bool:
        if name not in KNOBS:
            raise KeyError(f"{name} is not tunable (allowlist: {sorted(KNOBS)})")
        k = KNOBS[name]
        v = clamp(value, k)
        if isinstance(self.base[name], int) and not isinstance(self.base[name], bool):
            v = int(round(v))
        old = self._get(name)
        if v == old:
            return False
        a, b = k.path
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
            self.held.setdefault(sym, deque(maxlen=20000)).append((self.clock(), usd * dt_h))

    def _window(self, xs, t_of):
        cut = self.clock() - self.window_h * 3600
        return [x for x in xs if t_of(x) >= cut]

    def cost_rate(self, sym: str) -> float:
        """Trading cost per $ held per hour on this market, in %/h, over the window (0 until enough data)."""
        ss = self._window([s for s in self.samples if s.sym == sym], lambda s: s.t)
        hh = self._window(self.held.get(sym, []), lambda x: x[0])
        usd_h = sum(x[1] for x in hh)
        if len(ss) < 10 or usd_h < 24 * 100:            # at least 10 hedged fills and 2,400 $-hours
            return 0.0
        return min(MAX_COST_RATE_PCT_H, max(0.0, sum(s.cost_usd for s in ss) / usd_h * 100.0))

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
        target = clamp(target_fn(xs), k)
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
        self.climb = {"phase": "best", "best": None, "best_cost": None, "dir": 1, "need": self.min_samples,
                      "since": self.clock(), "reversals": 0}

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
            c["best_cost"] = m
            nxt = arm + c["dir"] * k.step
            if not k.lo <= nxt <= k.hi:
                c["dir"] = -c["dir"]
                nxt = arm + c["dir"] * k.step
            c["phase"] = "trial"
            return self._go(name, nxt, f"try offset {nxt}: offset {arm} costs {m:.2f} bps ({len(costs)} fills)")
        if m < c["best_cost"] - max(self.min_improve_bps, se):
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
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"overrides": self.overrides, "history": self.history,
                                       "climb": self.climb}), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError:
            log.exception("could not persist tuning state")

    def _load(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log.error("tuning state %s unreadable: starting from the config's values", self.state_path)
            return
        self.history = list(d.get("history") or [])[-200:]
        for name, v in (d.get("overrides") or {}).items():
            if name in KNOBS:                               # anything else in the file is ignored, never applied
                a, b = KNOBS[name].path
                self.dn[a][b] = clamp(v, KNOBS[name])
                self.overrides[name] = self.dn[a][b]
        cl = d.get("climb") or {}
        if cl.get("best") is not None:
            self.climb.update({k: cl[k] for k in ("phase", "best", "best_cost", "dir", "need", "reversals") if k in cl})
            self.climb["since"] = self.clock()

    def text(self) -> str:
        rows = [f"tuning {'ON' if self.enabled else 'OFF'}; samples {len(self.samples)}; climb {self.climb}"]
        for name, k in KNOBS.items():
            rows.append(f"  {name:<20} now {self._get(name)}  config {self.base[name]}  bounds [{k.lo}, {k.hi}]  ({k.rule})")
        for h in self.history[-8:]:
            rows.append(f"  {h}")
        return "\n".join(rows)
