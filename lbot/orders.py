"""Order intents, tracked orders, fills, and the Approved wrapper.

`Approved` is how "no order without risk checks" is enforced structurally: an exchange adapter only
accepts Approved items, and only RiskManager (which holds the module-private _MINT token) can build
one. A raw Place/Modify can be constructed by anyone but can never reach an exchange.
"""
from __future__ import annotations

from dataclasses import dataclass, field

_MINT = object()          # held only by risk.py


@dataclass(frozen=True)
class Place:
    symbol: str
    is_ask: bool
    price: float
    size: float
    cid: int                         # client order index, unique across markets
    tif: str = "post_only"           # post_only | ioc
    reduce_only: bool = False
    tag: str = "quote"               # quote | unwind | flatten


@dataclass(frozen=True)
class Modify:
    symbol: str
    cid: int
    price: float
    size: float
    is_ask: bool = False             # carried for the risk checks, not sent


@dataclass(frozen=True)
class Cancel:
    symbol: str
    cid: int


@dataclass(frozen=True)
class CancelAll:
    symbol: str | None = None        # None = every market


Op = Place | Modify | Cancel | CancelAll


@dataclass(frozen=True)
class Approved:
    op: Op
    reason: str = ""
    t: float | None = None           # when the gate approved it; adapters refuse stale approvals
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self._token is not _MINT:
            raise PermissionError("Approved can only be minted by RiskManager")


def _mint(op: Op, reason: str = "", t: float | None = None) -> Approved:
    return Approved(op, reason, t, _MINT)


@dataclass
class LiveOrder:
    cid: int
    symbol: str
    is_ask: bool
    price: float
    size: float                      # remaining
    orig_size: float
    created: float
    modified: float
    status: str = "pending"          # pending | open | cancelling
    exch_id: int | None = None
    reduce_only: bool = False
    tag: str = "quote"
    tif: str = "post_only"
    active_at: float = 0.0           # paper: when the order starts resting (placement latency)
    queue_ahead: float = 0.0         # paper: size queued in front of us at our price
    cancel_at: float | None = None   # paper: when a cancel takes effect


@dataclass(frozen=True)
class Fill:
    symbol: str
    is_ask: bool                     # True = we sold
    price: float
    size: float
    ts: float
    cid: int
    fee_usd: float = 0.0
    maker: bool = True
    fair: float | None = None        # fair price when it happened, for mark-out analysis
    mid: float | None = None


class Veto(Exception):
    """RiskManager refused an op; `.reason` is a short code used in the journal counters."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason
