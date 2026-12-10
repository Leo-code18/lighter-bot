"""Reference prices from other venues (Binance USDT-perp, Hyperliquid), public WebSocket data only.

The bot never quotes off Lighter's own book alone: fair = (reference mid) x (slow basis), where the
basis is an EMA of lighter_mid / reference_mid per source. A flat market gives fair == Lighter mid;
a fast jump on the reference moves fair AHEAD of Lighter's book, so a resting quote that is about to
be run over can be pulled or repriced first. Each source has its own basis, so a constant offset
between venues (USDT vs USDG, funding premium) never counts as disagreement.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

import websockets

log = logging.getLogger("lbot.ref")


@dataclass
class RefQuote:
    fair: float                 # basis-adjusted reference mid, in Lighter's price units
    n_sources: int
    age_s: float                # age of the OLDEST source used
    div_bps: float              # spread between the basis-adjusted estimates (0 with one source)
    basis_bps: dict             # per source: current basis vs 1.0, in bps
    warm: bool                  # every used source has a settled basis


class Reference:
    def __init__(self, sources: list[str], max_age_s: float, max_div_bps: float, basis_tau_s: float,
                 basis_max_bps: float, warm_s: float = 20.0, clock: Callable[[], float] = time.time,
                 mode: str = "first"):
        self.sources = sources
        self.mode = mode            # first: fair from the first fresh source in `sources` order, the
                                    # others only cross-check it; mean: average of all fresh sources
        self.max_age_s = max_age_s
        self.max_div_bps = max_div_bps
        self.tau = basis_tau_s
        self.basis_max_bps = basis_max_bps
        self.warm_s = warm_s
        self.clock = clock
        self.mid: dict[tuple[str, str], tuple[float, float]] = {}        # (src, sym) -> (mid, t)
        self.basis: dict[tuple[str, str], float] = {}
        self._basis_t: dict[tuple[str, str], float] = {}
        self._basis_start: dict[tuple[str, str], float] = {}
        self.hist: dict[tuple[str, str], deque] = {}
        self.connected: dict[str, bool] = {s: False for s in sources}

    def update(self, src: str, sym: str, mid: float, t: float | None = None) -> None:
        t = self.clock() if t is None else t
        if not (mid > 0 and math.isfinite(mid)):
            return
        k = (src, sym)
        self.mid[k] = (mid, t)
        h = self.hist.setdefault(k, deque())
        h.append((t, mid))
        while h and h[0][0] < t - 30.0:
            h.popleft()

    def observe_lighter(self, sym: str, lighter_mid: float) -> None:
        """Advance every source's basis toward lighter_mid / source_mid."""
        now = self.clock()
        for src in self.sources:
            k = (src, sym)
            m = self.mid.get(k)
            if m is None or now - m[1] > self.max_age_s:
                continue
            target = lighter_mid / m[0]
            if k not in self.basis:
                self.basis[k] = target
                self._basis_start[k] = now
                self._basis_t[k] = now
                continue
            dt = max(0.0, now - self._basis_t[k])
            a = 1.0 - math.exp(-dt / self.tau) if self.tau > 0 else 1.0
            self.basis[k] += a * (target - self.basis[k])
            self._basis_t[k] = now

    def quote(self, sym: str) -> RefQuote | None:
        now = self.clock()
        ests: list[tuple[float, float, str]] = []
        warm = True
        basis_bps = {}
        for src in self.sources:
            k = (src, sym)
            m, b = self.mid.get(k), self.basis.get(k)
            if m is None or b is None:
                continue
            age = now - m[1]
            if age > self.max_age_s:
                continue
            bb = (b - 1.0) * 1e4
            basis_bps[src] = bb
            if abs(bb) > self.basis_max_bps:
                continue
            if now - self._basis_start.get(k, now) < self.warm_s:
                warm = False
            ests.append((m[0] * b, age, src))
        if not ests:
            return None
        vals = [e[0] for e in ests]
        fair = vals[0] if self.mode == "first" else sum(vals) / len(vals)
        div = (max(vals) - min(vals)) / fair * 1e4 if len(vals) > 1 else 0.0
        age = ests[0][1] if self.mode == "first" else max(e[1] for e in ests)
        return RefQuote(fair, len(ests), age, div, basis_bps, warm)

    def move_bps(self, sym: str, window_s: float) -> float:
        """Signed move (bps) of the reference over the last `window_s`: the first fresh source in `first`
        mode, the largest of any source in `mean` mode."""
        now = self.clock()
        best = 0.0
        for src in self.sources:
            h = self.hist.get((src, sym))
            if not h or now - h[-1][0] > self.max_age_s:
                continue
            past = None
            for t, m in h:
                if t >= now - window_s:
                    past = m
                    break
            if past is None:
                continue
            mv = (h[-1][1] - past) / past * 1e4
            if self.mode == "first":
                return mv
            if abs(mv) > abs(best):
                best = mv
        return best


# --------------------------------------------------------------------------------------------
# source clients

class _WsSource:
    name = "?"

    def __init__(self, ref: Reference, symbols: dict[str, dict], clock=time.time):
        self.ref = ref
        self.symbols = symbols          # lighter symbol -> {source: venue symbol}
        self.clock = clock
        self._stop = False
        self.msgs = 0

    def url(self) -> str: ...
    def subscribe_msgs(self) -> list[str]: return []
    def handle(self, msg: dict) -> None: ...

    async def run(self) -> None:
        backoff = 1.0
        while not self._stop:
            t_up = None
            try:
                async with websockets.connect(self.url(), max_size=None, ping_interval=20,
                                              ping_timeout=20, proxy=None) as ws:
                    self.ref.connected[self.name] = True
                    t_up = time.monotonic()
                    for m in self.subscribe_msgs():
                        await ws.send(m)
                    while not self._stop:
                        raw = await asyncio.wait_for(ws.recv(), timeout=20.0)
                        self.msgs += 1
                        try:
                            self.handle(json.loads(raw))
                        except (KeyError, ValueError, TypeError):
                            continue
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("%s reference ws down (%s); retry in %.0fs", self.name, e, backoff)
            finally:
                self.ref.connected[self.name] = False
            if self._stop:
                break
            if t_up is not None and time.monotonic() - t_up > 10.0:
                backoff = 1.0      # only a connection that held resets the back-off (see marketdata.HELD_S)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    def stop(self) -> None:
        self._stop = True


class BinanceSource(_WsSource):
    name = "binance"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rev = {v["binance"].lower(): s for s, v in self.symbols.items() if "binance" in v}

    def url(self) -> str:
        streams = "/".join(f"{v}@bookTicker" for v in self.rev)
        return f"wss://fstream.binance.com/stream?streams={streams}"

    def handle(self, msg: dict) -> None:
        d = msg.get("data", msg)
        if d.get("e") != "bookTicker":
            return
        sym = self.rev.get(d["s"].lower())
        if sym:
            self.ref.update(self.name, sym, (float(d["b"]) + float(d["a"])) / 2, self.clock())


class HyperliquidSource(_WsSource):
    name = "hyperliquid"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rev = {v["hyperliquid"]: s for s, v in self.symbols.items() if "hyperliquid" in v}

    def url(self) -> str:
        return "wss://api.hyperliquid.xyz/ws"

    def subscribe_msgs(self) -> list[str]:
        return [json.dumps({"method": "subscribe", "subscription": {"type": "bbo", "coin": c}})
                for c in self.rev]

    def handle(self, msg: dict) -> None:
        if msg.get("channel") != "bbo":
            return
        d = msg["data"]
        sym = self.rev.get(d["coin"])
        bid, ask = d["bbo"]
        if sym and bid and ask:
            self.ref.update(self.name, sym, (float(bid["px"]) + float(ask["px"])) / 2, self.clock())


SOURCE_CLASSES = {"binance": BinanceSource, "hyperliquid": HyperliquidSource}


def build_sources(ref: Reference, cfg_ref: dict, markets: list[str]) -> list[_WsSource]:
    syms = {m: cfg_ref["symbols"][m] for m in markets}
    return [SOURCE_CLASSES[s](ref, syms) for s in cfg_ref["sources"]]
