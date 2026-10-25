"""Exchange port: what the engine needs from an order venue (simulated or real).

submit() accepts ONLY Approved ops (see orders.py): an exchange adapter cannot be handed a raw
order, so the risk gate cannot be skipped by any code path.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .orders import _MINT, Approved, Fill, LiveOrder


@dataclass
class OpResult:
    ok: bool
    detail: str = ""
    code: int | None = None


@dataclass
class SubmitReport:
    results: list[OpResult] = field(default_factory=list)
    requests_used: int = 0
    rate_limited: bool = False
    error: str | None = None
    retry_after: float | None = None     # venue's back-off in s (TxFlow Retry-After); None = Lighter's 60 s


class Exchange:
    name = "abstract"
    on_fill: Callable[[Fill], None] | None = None
    on_order_event: Callable[[str, LiveOrder, str], None] | None = None   # (event, order, detail)

    async def start(self) -> None: ...
    async def stop(self) -> None: ...

    @staticmethod
    def require_approved(ops: list) -> list[Approved]:
        for o in ops:
            if not isinstance(o, Approved) or getattr(o, "_token", None) is not _MINT:
                raise TypeError(f"exchange refuses unapproved op {type(o).__name__}: "
                                "every order must pass RiskManager.approve()")
        return ops

    async def submit(self, ops: list[Approved]) -> SubmitReport:
        raise NotImplementedError

    def live_orders(self, sym: str | None = None) -> list[LiveOrder]:
        raise NotImplementedError

    def order(self, cid: int) -> LiveOrder | None:
        raise NotImplementedError

    def pos_units(self, sym: str) -> float:
        raise NotImplementedError

    def equity(self) -> float | None:
        raise NotImplementedError

    def liq_distance_pct(self, sym: str) -> float | None:
        return None

    def healthy(self) -> bool:
        return True
