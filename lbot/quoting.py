"""Pure quoting maths: target bid/ask from fair price, inventory and volatility. No I/O, no state.

fair is the reference-led price (reference.py). Inventory skews the reservation price AGAINST the
position (long -> both quotes shift down, so asks fill sooner) and shrinks the side that would add
to it, until at the inventory cap that side is not quoted at all.
"""
from __future__ import annotations

from dataclasses import dataclass

from .markets import MarketSpec


@dataclass(frozen=True)
class Target:
    is_ask: bool
    price: float
    size: float


@dataclass(frozen=True)
class QuoteDecision:
    bid: Target | None
    ask: Target | None
    half_spread_bps: float
    skew_bps: float
    inv_frac: float
    notes: tuple = ()


def compute_quotes(spec: MarketSpec, fair: float, best_bid: float | None, best_ask: float | None,
                   inv_usd: float, vol_bps: float, q: dict, max_inv_usd: float,
                   soft_inv_frac: float, pull_bid: bool = False, pull_ask: bool = False,
                   bid_extra_bps: float = 0.0, ask_extra_bps: float = 0.0,
                   room_usd: float | None = None) -> QuoteDecision:
    notes = []
    inv_frac = max(-1.0, min(1.0, inv_usd / max_inv_usd)) if max_inv_usd > 0 else 0.0
    skew = q["skew_bps"] * inv_frac
    half = max(q["min_edge_bps"], q["half_spread_bps"] + q["vol_mult"] * vol_bps)
    res = fair * (1.0 - skew / 1e4)
    bid_px = res * (1.0 - (half + bid_extra_bps) / 1e4)
    ask_px = res * (1.0 + (half + ask_extra_bps) / 1e4)
    # never closer to fair than min_edge, even when skew pulls the reducing side in
    bid_px = min(bid_px, fair * (1.0 - q["min_edge_bps"] / 1e4))
    ask_px = max(ask_px, fair * (1.0 + q["min_edge_bps"] / 1e4))
    bid_px = spec.floor_px(bid_px)
    ask_px = spec.ceil_px(ask_px)
    # a post-only order that would cross is rejected by the exchange: stay one tick behind the touch
    if best_ask is not None:
        bid_px = min(bid_px, spec.floor_px(best_ask - spec.tick))
    if best_bid is not None:
        ask_px = max(ask_px, spec.ceil_px(best_bid + spec.tick))

    def size_for(px: float, adding: bool) -> float:
        f = abs(inv_frac)
        if adding:
            if f >= 1.0:
                return 0.0
            over = max(0.0, f - soft_inv_frac) / max(1e-9, 1.0 - soft_inv_frac)
            mult = 1.0 - over * (1.0 - q["size_min_frac"])
        else:
            mult = 1.0 + 0.5 * f
        usd = q["size_usd"] * mult
        if adding:
            usd = min(usd, max(0.0, max_inv_usd - abs(inv_usd)))     # never past this market's cap if filled
            if room_usd is not None:                                   # nor past the gross budget
                usd = min(usd, max(0.0, room_usd))
        # base size from fair so both sides match; an adding order is sized at its own (higher) price
        # when that is above fair, so its notional never exceeds the room it was given
        s = spec.floor_sz(usd / (max(fair, px) if adding else fair))
        return s if s >= spec.min_size(px) else 0.0

    long_ = inv_usd > 0
    short_ = inv_usd < 0
    bid_size = size_for(bid_px, adding=not short_)         # a bid adds unless we are short
    ask_size = size_for(ask_px, adding=not long_)
    if inv_frac >= 1.0:
        bid_size = 0.0
        notes.append("long-cap")
    if inv_frac <= -1.0:
        ask_size = 0.0
        notes.append("short-cap")
    bid = Target(False, bid_px, bid_size) if bid_size > 0 and not pull_bid and bid_px > 0 else None
    ask = Target(True, ask_px, ask_size) if ask_size > 0 and not pull_ask and ask_px > 0 else None
    if pull_bid:
        notes.append("pull-bid")
    if pull_ask:
        notes.append("pull-ask")
    if bid and ask and bid.price >= ask.price:      # cannot happen with min_edge > 0; belt and braces
        bid, ask = None, None
        notes.append("self-cross-guard")
    return QuoteDecision(bid, ask, half, skew, inv_frac, tuple(notes))
