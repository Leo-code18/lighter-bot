"""Volatility guard: one shared core module, called by the market maker's engine and by the delta-neutral pair.

Modes (config `volguard`, each switchable; defaults chosen by the backtest in docs/volatility.md):
  events   scheduled blackouts around US macro events (data/events.yaml: FOMC, CPI, NFP, election night):
           from `before_min` before to `after_min` after, no new quotes, entries, flips or rebalances;
  windows  recurring hour-of-day / weekday blackouts (only windows the price history supports);
  live     1-minute filter on the reference price, per clock minute: when the minute's range or its move from
           the previous minute's close exceeds that market's threshold, new risk pauses until no minute has
           exceeded it for `calm_min` minutes (markets without thresholds are not filtered);
  pair     advice for the pair bot ahead of a scheduled event: lower leverage, tighter auto-deleverage
           thresholds (positions stay open).
The guard never closes a position. It only answers "may new risk be added now?" and gives advice; callers
keep their own exits (reduce-only unwinds, loss halts) exactly as before.

Interface (stable, the pair bot relies on it):
  VolGuard.from_cfg(cfg, root, clock)        build from the merged config
  observe(sym, price, t=None)                feed the reference price (any cadence, >= 1 per few seconds)
  reasons(sym, now=None) -> list[str]        [] = clear; else "event:CPI", "window:us-open", "vol:range",
                                             "vol:jump" or "vol:calm" (constant strings; numbers in status())
  blocked(sym, now=None) -> bool             reasons() != []
  scheduled(now=None) -> str | None          the event/window blackout alone (all symbols)
  pair_advice(now=None) -> PairAdvice|None   from `lead_min` before an event's BLACKOUT START until its end:
                                             scales to apply (the caller applies them; the guard does not)
  next_event(now=None) -> Event | None
  status(now=None) -> dict                   for logs and the console
"""
from __future__ import annotations

import logging
import math
import time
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
    # the two windows the history ranks worst; `enabled: true` alone switches both on
    "windows": {"enabled": False, "list": [
        {"name": "us-open", "tz": "America/New_York", "days": "mon-fri", "start": "09:30", "end": "10:30"},
        {"name": "us-data", "tz": "America/New_York", "days": "mon-fri", "start": "08:25", "end": "09:00"}]},
    # live: judged per clock minute, like the candles the thresholds come from: the minute's running range
    # (high - low) and its move from the previous minute's last price. `shadow` records trips (status, the
    # engine's journal) while the filter is off, so every run collects evidence at no cost.
    "live": {"enabled": False, "shadow": True, "calm_min": 5,
             "by_market": {"BTC": {"max_range_bps": 51.0, "max_jump_bps": 37.0},
                           "ETH": {"max_range_bps": 74.0, "max_jump_bps": 53.0},
                           "SOL": {"max_range_bps": 83.0, "max_jump_bps": 58.0},
                           # LIT (Binance LITUSDT, 26 Apr - 26 Oct 2026): 4x BTC's 1-min vol
                           "LIT": {"max_range_bps": 207.0, "max_jump_bps": 143.0},
                           "LIT/USDC": {"max_range_bps": 207.0, "max_jump_bps": 143.0}}},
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
    adl_scale: float            # make auto-deleverage start EARLIER: a distance-to-liquidation (or margin buffer)
                                # threshold D becomes D / adl_scale; a leverage or margin-use threshold L becomes
                                # L x adl_scale. Either way only ever tighter (adl_scale is in (0, 1])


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
        self.calm_s = float(self.p["live"]["calm_min"]) * 60.0
        self._min: dict[str, list] = {}            # sym -> [minute start, hi, lo, last, previous minute's last]
        self._over: dict[str, float] = {}          # last time a minute exceeded the thresholds
        self._kind: dict[str, str] = {}            # "vol:range" / "vol:jump" of the last excess
        self._last: dict[str, tuple[float, float]] = {}   # sym -> (range_bps, move_bps) of the current minute
        self.trips: list[tuple[float, str, str, float, float]] = []   # (t, sym, kind, range, move), last 200
        self.on_trip: Callable[[str, str, float, float], None] | None = None   # (sym, kind, range, move)
        self._warned: set = set()
        if self.p["enabled"] and (self.event_blackout or self.p["pair"]["enabled"]):
            if self.next_event() is None:
                log.warning("volguard: the event calendar has no future events: event blackouts and pair advice do "
                            "nothing until data/events.yaml is extended")
            elif self.kinds_run_out():
                log.warning("volguard: the event calendar has no %s left: event blackouts and pair advice do nothing "
                            "for %s until data/events.yaml is extended", self.run_out_text(),
                            "it" if len(self.kinds_run_out()) == 1 else "them")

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
    def thresholds(self, sym: str) -> tuple[float, float] | None:
        m = (self.p["live"].get("by_market") or {}).get(sym)
        if not m:
            return None
        return float(m["max_range_bps"]), float(m["max_jump_bps"])

    def observe(self, sym: str, price: float, t: float | None = None) -> None:
        lv = self.p["live"]
        if not self.p["enabled"] or not (lv["enabled"] or lv.get("shadow")):
            return
        if not price or not math.isfinite(price) or price <= 0:
            return
        th = self.thresholds(sym)
        if th is None:
            if sym not in self._warned:
                self._warned.add(sym)
                log.warning("volguard: no live thresholds for %s (volguard.live.by_market): not filtered", sym)
            return
        t = self.clock() if t is None else t
        m0 = t // 60 * 60
        st = self._min.get(sym)
        if st is None or m0 < st[0]:                       # first sample, or the clock stepped back: restart
            st = self._min[sym] = [m0, price, price, price, None]
            if self._over.get(sym, -1e18) > t:
                self._over[sym] = t
        elif m0 > st[0]:                                   # a new clock minute
            prev = st[3] if m0 - st[0] <= 120 else None    # after a gap the old close says nothing
            st[:] = [m0, price, price, price, prev]
        else:
            st[1], st[2], st[3] = max(st[1], price), min(st[2], price), price
        rng = (st[1] - st[2]) / price * 1e4
        move = abs(price - st[4]) / st[4] * 1e4 if st[4] else 0.0
        self._last[sym] = (rng, move)
        kind = "vol:range" if rng > th[0] else "vol:jump" if move > th[1] else None
        if kind:
            fresh = t - self._over.get(sym, -1e18) >= self.calm_s
            self._over[sym], self._kind[sym] = t, kind
            if fresh:
                self.trips.append((t, sym, kind, round(rng, 1), round(move, 1)))
                del self.trips[:-200]
                if self.on_trip:
                    self.on_trip(sym, kind, rng, move)

    def live(self, sym: str, now: float | None = None) -> str | None:
        if not self.p["enabled"] or not self.p["live"]["enabled"]:
            return None
        now = self.clock() if now is None else now
        t_over = self._over.get(sym)
        if t_over is None:
            return None
        if now - t_over < 1.0:
            return self._kind.get(sym, "vol:range")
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

    def kinds_run_out(self, now: float | None = None) -> dict[str, float]:
        """Kinds that come round (three or more in the calendar) and have none left: {kind: end of its last one}.
        A calendar that still holds next year's FOMC meetings says nothing about a CPI that is missing."""
        now = self.clock() if now is None else now
        last: dict[str, list[float]] = {}
        for e in self.events:
            last.setdefault(e.kind, []).append(e.end)
        return {k: max(v) for k, v in sorted(last.items()) if len(v) >= 3 and max(v) <= now}

    def run_out_text(self, now: float | None = None) -> str:
        """'CPI (the last one 2026-12-10) or NFP (the last one 2026-12-04)'; '' when no kind has run out."""
        return " or ".join(f"{k} (the last one {datetime.fromtimestamp(t, timezone.utc):%Y-%m-%d})"
                           for k, t in self.kinds_run_out(now).items())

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
        """From `lead_min` before an event's blackout START (a CPI at 08:30 ET with its 30 min lead-in: from
        06:00 ET) until the blackout ends: scale leverage and the auto-deleverage trigger distance down. Advice
        only: the caller applies it; positions stay open and nothing here ever asks for a close."""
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
                "live": {s: self.live(s, now) for s in self._min},
                "minute_bps": {s: {"range": round(r, 1), "move": round(m, 1)} for s, (r, m) in self._last.items()},
                "trips": len(self.trips),
                "next_event": None if e is None else {"kind": e.kind, "name": e.name,
                                                      "start_utc": datetime.fromtimestamp(e.start, timezone.utc)
                                                      .strftime("%Y-%m-%d %H:%M"),
                                                      "in_min": round((e.start - now) / 60, 1)}}

