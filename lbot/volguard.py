"""Volatility guard: one shared core module, called by the market maker's engine and by the delta-neutral pair.

Modes (config `volguard`, each switchable; defaults chosen by the backtest in docs/volatility.md):
  events   scheduled blackouts around US macro events (data/events.yaml: FOMC, CPI, NFP, election night):
           from `before_min` before to `after_min` after, no new quotes, entries, flips or rebalances;
  windows  recurring hour-of-day / weekday blackouts (only windows the price history supports);
  live     1-minute filter on the reference price: when its 1-minute range or 1-minute move exceeds a
           threshold, new risk pauses until the price has stayed below the thresholds for `calm_min` minutes;
  pair     advice for the pair bot ahead of a scheduled event: lower leverage, tighter auto-deleverage
           thresholds (positions stay open).
The guard never closes a position. It only answers "may new risk be added now?" and gives advice; callers
keep their own exits (reduce-only unwinds, loss halts) exactly as before.

Interface (stable, the pair bot relies on it):
  VolGuard.from_cfg(cfg, root, clock)        build from the merged config
  observe(sym, price, t=None)                feed the reference price (any cadence, >= 1 per few seconds)
  reasons(sym, now=None) -> list[str]        [] = clear; else e.g. ["event:CPI"], ["vol:range 31.2bps"]
  blocked(sym, now=None) -> bool             reasons() != []
  scheduled(now=None) -> str | None          the event/window blackout alone (all symbols)
  pair_advice(now=None) -> PairAdvice|None   inside `lead_min` of an event (or during it): scales to apply
  next_event(now=None) -> Event | None
  status(now=None) -> dict                   for logs and the console
"""
from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

import yaml
from zoneinfo import ZoneInfo

log = logging.getLogger("lbot.volguard")
ET = ZoneInfo("America/New_York")
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

# Defaults follow the backtest in docs/volatility.md (25 Oct 2026). Blackouts that cost volume (events,
# windows, live) are OFF: the replay showed no cost-per-volume gain for any of them. Each is one line to
# enable, and the 3-10 Nov paper A/B decides. The pair advice costs no volume and is ON. Live thresholds
# sit at each coin's 6-month 99.9th percentile of 1-minute range / move (data/vol_profile.json).
DEFAULTS = {
    "enabled": True,
    "events": {"enabled": False, "file": "data/events.yaml", "before_min": 30, "after_min": 30, "kinds": None},
    "windows": {"enabled": False, "list": []},
    "live": {"enabled": False, "window_s": 60, "max_range_bps": 51.0, "max_jump_bps": 37.0, "calm_min": 5,
             "by_market": {"ETH": {"max_range_bps": 74.0, "max_jump_bps": 53.0},
                           "SOL": {"max_range_bps": 83.0, "max_jump_bps": 58.0}}},
    "pair": {"enabled": True, "lead_min": 120, "leverage_scale": 0.5, "adl_scale": 0.75},
}


@dataclass(frozen=True)
class Event:
    kind: str
    name: str
    at: float | None          # the release time (UTC epoch s); None for a span event
    start: float              # blackout start
    end: float                # blackout end


@dataclass(frozen=True)
class Window:
    name: str
    days: frozenset            # 0 = Monday ... 6 = Sunday, in `tz`
    start_min: int             # minutes after local midnight
    end_min: int               # exclusive; may be < start_min (wraps past midnight, judged by start day)
    tz: str = "UTC"

    def active(self, t: float) -> bool:
        local = datetime.fromtimestamp(t, ZoneInfo(self.tz))
        m = local.hour * 60 + local.minute
        if self.start_min <= self.end_min:
            return local.weekday() in self.days and self.start_min <= m < self.end_min
        if m >= self.start_min:                                  # wrapping window, before midnight
            return local.weekday() in self.days
        return (local.weekday() - 1) % 7 in self.days and m < self.end_min


@dataclass(frozen=True)
class PairAdvice:
    event: Event
    starts_in_s: float          # <= 0 while the blackout is running
    leverage_scale: float       # multiply the pair's leverage cap by this
    adl_scale: float            # multiply the pair's auto-deleverage / margin-ratio trigger distance by this


def parse_local(s: str, tz=ET) -> float:
    """'2026-11-10 08:30' in `tz` (default ET) -> UTC epoch seconds; an explicit 'Z'/offset is honoured."""
    s = s.strip()
    if s.endswith("Z"):
        return datetime.fromisoformat(s[:-1]).replace(tzinfo=timezone.utc).timestamp()
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.timestamp()


def _days(spec) -> frozenset:
    if spec in (None, "", "all", "daily"):
        return frozenset(range(7))
    out = set()
    for part in (spec if isinstance(spec, list) else str(spec).split(",")):
        part = part.strip().lower()
        if "-" in part:
            a, b = (DAYS.index(x[:3]) for x in part.split("-"))
            out.update(range(a, b + 1) if a <= b else list(range(a, 7)) + list(range(0, b + 1)))
        elif part:
            out.add(DAYS.index(part[:3]))
    return frozenset(out)


def _hhmm(s: str) -> int:
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)


def parse_windows(items: Iterable[dict]) -> list[Window]:
    return [Window(str(w.get("name", f"w{i}")), _days(w.get("days")), _hhmm(w["start"]), _hhmm(w["end"]),
                   str(w.get("tz", "UTC"))) for i, w in enumerate(items or [])]


def load_calendar(path: Path, before_min: float = 30, after_min: float = 30,
                  kinds: Iterable[str] | None = None) -> list[Event]:
    """Read data/events.yaml. `before_min`/`after_min` apply to every event; a kind's own values in the file
    (FOMC: longer, it has a press conference) override them."""
    p = Path(path)
    if not p.exists():
        log.warning("volguard: no event calendar at %s: scheduled blackouts are off", p)
        return []
    doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    d = {"before_min": before_min, "after_min": after_min}    # config values; per-kind file values win
    per_kind = doc.get("kinds") or {}
    want = {k.upper() for k in kinds} if kinds else None
    out = []
    for e in doc.get("events") or []:
        kind = str(e.get("kind", "EVENT")).upper()
        if want is not None and kind not in want:
            continue
        k = {**d, **(per_kind.get(kind) or {})}
        tz = ZoneInfo(e["tz"]) if e.get("tz") else ET
        if "at" in e:
            at = parse_local(str(e["at"]), tz)
            out.append(Event(kind, str(e.get("name", kind)), at, at - float(k["before_min"]) * 60,
                             at + float(k["after_min"]) * 60))
        else:
            out.append(Event(kind, str(e.get("name", kind)), None, parse_local(str(e["start"]), tz),
                             parse_local(str(e["end"]), tz)))
    return sorted(out, key=lambda ev: ev.start)


def merge(base: dict, over: dict | None) -> dict:
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in (over or {}).items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


class VolGuard:
    def __init__(self, p: dict | None = None, events: Iterable[Event] = (), clock: Callable[[], float] = time.time):
        self.p = merge(DEFAULTS, p)
        self.clock = clock
        self.events = sorted(events, key=lambda e: e.start)      # for blackouts and/or pair advice
        self.event_blackout = bool(self.p["events"]["enabled"])
        self.windows = parse_windows(self.p["windows"]["list"]) if self.p["windows"]["enabled"] else []
        lv = self.p["live"]
        self.window_s = float(lv["window_s"])
        self.calm_s = float(lv["calm_min"]) * 60.0
        self._px: dict[str, deque] = {}
        self._over: dict[str, float] = {}          # last time the live thresholds were exceeded
        self._last: dict[str, tuple[float, float]] = {}   # sym -> (range_bps, jump_bps) at the last observation

    @classmethod
    def from_cfg(cls, cfg: dict, root=None, clock: Callable[[], float] = time.time, *,
                 variant: dict | None = None) -> "VolGuard":
        """The config's `volguard` section (a paper variant may override it); events read from its file."""
        p = merge(merge(DEFAULTS, cfg.get("volguard")), (variant or {}).get("volguard"))
        ev: list[Event] = []
        if p["enabled"] and (p["events"]["enabled"] or p["pair"]["enabled"]):
            f = Path(p["events"]["file"])
            if not f.is_absolute() and root is not None:
                f = Path(root) / f
            ev = load_calendar(f, p["events"]["before_min"], p["events"]["after_min"], p["events"]["kinds"])
        return cls(p, ev, clock)

    # ------------------------------------------------------------------ live filter
    def observe(self, sym: str, price: float, t: float | None = None) -> None:
        if not self.p["enabled"] or not self.p["live"]["enabled"]:
            return
        if not price or not math.isfinite(price) or price <= 0:
            return
        t = self.clock() if t is None else t
        d = self._px.setdefault(sym, deque())
        d.append((t, price))
        while d and d[0][0] < t - self.window_s:
            d.popleft()
        if len(d) < 2 or t - d[0][0] < 0.8 * self.window_s:
            return                                   # not a full minute yet: no judgement
        hi = max(p for _, p in d)
        lo = min(p for _, p in d)
        rng = (hi - lo) / price * 1e4
        jump = abs(price - d[0][1]) / d[0][1] * 1e4
        self._last[sym] = (rng, jump)
        max_rng, max_jump = self.thresholds(sym)
        if rng > max_rng or jump > max_jump:
            self._over[sym] = t

    def thresholds(self, sym: str) -> tuple[float, float]:
        lv = self.p["live"]
        m = (lv.get("by_market") or {}).get(sym) or {}
        return float(m.get("max_range_bps", lv["max_range_bps"])), float(m.get("max_jump_bps", lv["max_jump_bps"]))

    def live(self, sym: str, now: float | None = None) -> str | None:
        if not self.p["enabled"] or not self.p["live"]["enabled"]:
            return None
        now = self.clock() if now is None else now
        t_over = self._over.get(sym)
        if t_over is None:
            return None
        if now - t_over < 1.0:
            rng, jump = self._last.get(sym, (0.0, 0.0))
            return f"vol:range {rng:.1f}bps" if rng > self.thresholds(sym)[0] else f"vol:jump {jump:.1f}bps"
        if now - t_over < self.calm_s:
            return "vol:calm"
        return None

    # ------------------------------------------------------------------ scheduled
    def active_event(self, now: float | None = None) -> Event | None:
        now = self.clock() if now is None else now
        for e in self.events:
            if e.start <= now < e.end:
                return e
            if e.start > now:
                break
        return None

    def next_event(self, now: float | None = None) -> Event | None:
        now = self.clock() if now is None else now
        for e in self.events:
            if e.end > now:
                return e
        return None

    def scheduled(self, now: float | None = None) -> str | None:
        if not self.p["enabled"]:
            return None
        now = self.clock() if now is None else now
        e = self.active_event(now) if self.event_blackout else None
        if e is not None:
            return f"event:{e.kind}"
        for w in self.windows:
            if w.active(now):
                return f"window:{w.name}"
        return None

    # ------------------------------------------------------------------ answers
    def reasons(self, sym: str, now: float | None = None) -> list[str]:
        now = self.clock() if now is None else now
        return [r for r in (self.scheduled(now), self.live(sym, now)) if r]

    def blocked(self, sym: str, now: float | None = None) -> bool:
        return bool(self.reasons(sym, now))

    def pair_advice(self, now: float | None = None) -> PairAdvice | None:
        """Inside `lead_min` before a scheduled event, or during its blackout: scale leverage and the
        auto-deleverage trigger distance down. Positions stay open; this never asks for a close."""
        if not self.p["enabled"] or not self.p["pair"]["enabled"]:
            return None
        now = self.clock() if now is None else now
        e = self.next_event(now)
        if e is None or e.start - now > float(self.p["pair"]["lead_min"]) * 60.0:
            return None
        pp = self.p["pair"]
        return PairAdvice(e, e.start - now, float(pp["leverage_scale"]), float(pp["adl_scale"]))

    def status(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        e = self.next_event(now)
        return {"scheduled": self.scheduled(now),
                "live": {s: self.live(s, now) for s in self._px},
                "next_event": None if e is None else {"kind": e.kind, "name": e.name,
                                                      "start_utc": datetime.fromtimestamp(e.start, timezone.utc)
                                                      .strftime("%Y-%m-%d %H:%M"),
                                                      "in_min": round((e.start - now) / 60, 1)}}

