"""Market specs (integer scaling, minimums) and the order book mirror.

Prices and sizes travel as integers on the wire (`price x 10^price_decimals`). Everything inside the
bot is float for readability, and is quantised to the tick in exactly one place: MarketSpec.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


def _to_int(s: str | float | int, dec: int) -> int:
    """'81722.5' with dec=1 -> 817225, without float error for typical wire strings."""
    if isinstance(s, (int, float)):
        return int(round(float(s) * 10 ** dec))
    s = s.strip()
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    whole, _, frac = s.partition(".")
    frac = (frac + "0" * dec)[:dec]
    v = int(whole or "0") * 10 ** dec + (int(frac) if frac else 0)
    return -v if neg else v


@dataclass(frozen=True)
class MarketSpec:
    symbol: str
    market_id: int
    price_dec: int
    size_dec: int
    min_base: float
    min_quote: float
    status: str = "active"

    @classmethod
    def from_details(cls, d: dict) -> "MarketSpec":
        return cls(d["symbol"], int(d["market_id"]), int(d["price_decimals"]), int(d["size_decimals"]),
                   float(d["min_base_amount"]), float(d["min_quote_amount"]), d.get("status", "active"))

    @property
    def tick(self) -> float:
        return 10.0 ** -self.price_dec

    @property
    def step(self) -> float:
        return 10.0 ** -self.size_dec

    def px_i(self, p: float | str) -> int:
        return _to_int(p, self.price_dec)

    def px_f(self, i: int) -> float:
        return i / 10 ** self.price_dec

    def sz_i(self, s: float | str) -> int:
        return _to_int(s, self.size_dec)

    def sz_f(self, i: int) -> float:
        return i / 10 ** self.size_dec

    def floor_px(self, p: float) -> float:
        return self.px_f(math.floor(p * 10 ** self.price_dec + 1e-7))

    def ceil_px(self, p: float) -> float:
        return self.px_f(math.ceil(p * 10 ** self.price_dec - 1e-7))

    def floor_sz(self, s: float) -> float:
        return self.sz_f(math.floor(s * 10 ** self.size_dec + 1e-7))

    def min_size(self, price: float, buffer: float = 1.05) -> float:
        """Smallest legal order size at `price`: the larger of the base and the USD minimum."""
        need = max(self.min_base, self.min_quote / max(price, 1e-12)) * buffer
        return self.sz_f(math.ceil(need * 10 ** self.size_dec - 1e-7))


class Book:
    """Order book mirror kept in integer ticks. `apply` returns False on a nonce gap (resubscribe)."""

    def __init__(self, spec: MarketSpec):
        self.spec = spec
        self.bids: dict[int, int] = {}
        self.asks: dict[int, int] = {}
        self.nonce: int | None = None
        self.updated: float = 0.0          # local receive time of the last applied message
        self._bb: int | None = None
        self._ba: int | None = None
        self._dirty = True

    def reset(self) -> None:
        self.bids.clear()
        self.asks.clear()
        self.nonce = None
        self._dirty = True

    @property
    def ready(self) -> bool:
        return self.nonce is not None and bool(self.bids) and bool(self.asks)

    def _merge(self, side: dict[int, int], levels: list[dict]) -> None:
        for lv in levels:
            p = self.spec.px_i(lv["price"])
            s = self.spec.sz_i(lv["size"])
            if s <= 0:
                side.pop(p, None)
            else:
                side[p] = s
        self._dirty = True

    def snapshot(self, ob: dict, now: float) -> None:
        self.reset()
        self._merge(self.bids, ob.get("bids", []))
        self._merge(self.asks, ob.get("asks", []))
        self.nonce = ob.get("nonce")
        self.updated = now

    def apply(self, ob: dict, now: float) -> bool:
        if self.nonce is None:
            return False
        if ob.get("begin_nonce") != self.nonce:
            self.nonce = None
            return False
        self._merge(self.bids, ob.get("bids", []))
        self._merge(self.asks, ob.get("asks", []))
        self.nonce = ob.get("nonce")
        self.updated = now
        return True

    def _refresh(self) -> None:
        if self._dirty:
            self._bb = max(self.bids) if self.bids else None
            self._ba = min(self.asks) if self.asks else None
            self._dirty = False

    @property
    def best_bid(self) -> float | None:
        self._refresh()
        return None if self._bb is None else self.spec.px_f(self._bb)

    @property
    def best_ask(self) -> float | None:
        self._refresh()
        return None if self._ba is None else self.spec.px_f(self._ba)

    @property
    def crossed(self) -> bool:
        self._refresh()
        return self._bb is not None and self._ba is not None and self._bb >= self._ba

    @property
    def mid(self) -> float | None:
        b, a = self.best_bid, self.best_ask
        return None if b is None or a is None else (a + b) / 2

    @property
    def spread_bps(self) -> float | None:
        b, a = self.best_bid, self.best_ask
        if b is None or a is None:
            return None
        return (a - b) / ((a + b) / 2) * 1e4

    def size_at(self, price: float, is_ask: bool) -> float:
        side = self.asks if is_ask else self.bids
        return self.spec.sz_f(side.get(self.spec.px_i(price), 0))

    def imbalance(self, n: int = 3) -> float | None:
        """(bid - ask) / (bid + ask) size over the best n levels: +1 all bids, -1 all asks."""
        if not self.bids or not self.asks:
            return None
        b = sum(self.bids[p] for p in sorted(self.bids, reverse=True)[:n])
        a = sum(self.asks[p] for p in sorted(self.asks)[:n])
        return (b - a) / (b + a) if (a + b) else None

    def depth_usd(self, within_bps: float) -> tuple[float, float]:
        """(bid, ask) notional resting within `within_bps` of the mid."""
        m = self.mid
        if m is None:
            return 0.0, 0.0
        lo, hi = m * (1 - within_bps / 1e4), m * (1 + within_bps / 1e4)
        sp = self.spec
        bid = sum(sp.px_f(p) * sp.sz_f(s) for p, s in self.bids.items() if sp.px_f(p) >= lo)
        ask = sum(sp.px_f(p) * sp.sz_f(s) for p, s in self.asks.items() if sp.px_f(p) <= hi)
        return bid, ask
