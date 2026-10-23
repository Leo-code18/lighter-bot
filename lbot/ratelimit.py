"""Sliding-window request budget (copied from predictions-cup-bot, plus a breach counter).

Standard-tier Lighter accounts get ONE budget of 60 REST requests per minute that covers every call
including sendTx / sendTxBatch / nextNonce. A sliding log is exact for a sliding window and
conservative for a fixed one."""
from __future__ import annotations

import asyncio
import time
from collections import deque


class SlidingWindow:
    def __init__(self, limit: int, window: float = 60.0, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self.clock = clock
        self.stamps: deque[float] = deque()
        self.blocked_until = 0.0  # set after a 429/405
        self.breaches: deque[float] = deque()

    def _trim(self, now: float) -> None:
        while self.stamps and self.stamps[0] <= now - self.window:
            self.stamps.popleft()

    def used(self) -> int:
        self._trim(self.clock())
        return len(self.stamps)

    def available(self, reserve: int = 0) -> int:
        now = self.clock()
        if now < self.blocked_until:
            return 0
        self._trim(now)
        return max(0, self.limit - reserve - len(self.stamps))

    def try_acquire(self, n: int = 1, reserve: int = 0) -> bool:
        if self.available(reserve) >= n:
            now = self.clock()
            self.stamps.extend([now] * n)
            return True
        return False

    def wait_time(self, n: int = 1, reserve: int = 0) -> float:
        now = self.clock()
        if now < self.blocked_until:
            return self.blocked_until - now
        self._trim(now)
        excess = len(self.stamps) + n - (self.limit - reserve)
        if excess <= 0:
            return 0.0
        return max(0.0, self.stamps[excess - 1] + self.window - now) + 0.01

    async def acquire(self, n: int = 1, reserve: int = 0, max_wait: float | None = None) -> bool:
        """Wait for budget. Returns False if it would take longer than max_wait."""
        while True:
            if self.try_acquire(n, reserve):
                return True
            w = self.wait_time(n, reserve)
            if max_wait is not None and w > max_wait:
                return False
            await asyncio.sleep(min(w, 1.0) if w > 0 else 0.01)

    def block_for(self, seconds: float) -> None:
        self.blocked_until = max(self.blocked_until, self.clock() + seconds)

    def note_breach(self, cooldown_s: float = 60.0) -> int:
        """The exchange answered 429/405: back off for the firewall cooldown and count it.
        Returns how many breaches fall inside the last 10 minutes."""
        now = self.clock()
        self.breaches.append(now)
        while self.breaches and self.breaches[0] <= now - 600:
            self.breaches.popleft()
        self.block_for(cooldown_s)
        return len(self.breaches)
