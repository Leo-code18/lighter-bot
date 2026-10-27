"""dYdX v4: public market data (indexer REST + WebSocket) for the pair bot's PAPER mode.

Nothing here signs or sends an order: there is no dYdX order adapter yet, so a dYdX leg can only run in paper (the
gate refuses testnet/live; dn_config.check_pair_gate). Endpoints (all public, no account):
  REST  {indexer}/perpetualMarkets?ticker=X     specs, oracle price, IMF/MMF, nextFundingRate (fraction per HOUR)
        {indexer}/orderbooks/perpetualMarket/X  full book (re-sync)
        {indexer}/historicalFunding/X           settled hourly funding (fraction per hour, + = longs pay)
  WS    {ws}  channels v4_orderbook (snapshot: [{price,size}], deltas: [[price,size]], size 0 removes) and
        v4_trades (side = the TAKER's side)

dYdX's indexer book is a mirror of the chain's matching engine and can briefly show crossed or stale levels; the
feed uncrosses by dropping the levels on the side that was not just updated, and re-reads the full book from REST
every `resync_s`. Funding on dYdX has no interest floor and is set by the premium of its own (often thin) book.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

import aiohttp
import websockets

from .envs import EnvError
from .marketdata import Trade
from .markets import Book, MarketSpec

log = logging.getLogger("lbot.dydx")
HEADERS = {"User-Agent": "lbot-dn/1"}


@dataclass(frozen=True)
class DydxEnv:
    name: str
    indexer: str
    ws: str
    real_money: bool
    maker_fee_bps: float = 1.0          # tier 1 (on chain `feetiers`: 100 / 500 ppm)
    taker_fee_bps: float = 5.0
    block_ms: int = 1000                # an order reaches the book in about one block


DYDX_ENVS: dict[str, DydxEnv] = {
    "dydx": DydxEnv("dydx", "https://indexer.dydx.trade/v4", "wss://indexer.dydx.trade/v4/ws", True),
    "dydx_testnet": DydxEnv("dydx_testnet", "https://indexer.v4testnet.dydx.exchange/v4",
                            "wss://indexer.v4testnet.dydx.exchange/v4/ws", False),
}


def get_dydx_env(name: str) -> DydxEnv:
    try:
        return DYDX_ENVS[name]
    except KeyError:
        raise EnvError(f"unknown dYdX env {name!r}; choose one of {sorted(DYDX_ENVS)}") from None


def ticker(sym: str) -> str:
    return f"{sym}-USD"


def _dec(s: str) -> int:
    """Decimal places of a step string ('0.01' -> 2, '1' -> 0)."""
    d = Decimal(str(s)).normalize()
    return max(0, -d.as_tuple().exponent)


class DydxRest:
    def __init__(self, env: DydxEnv):
        self.env = env
        self._s: aiohttp.ClientSession | None = None

    async def __aenter__(self):
        self._s = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15), headers=HEADERS)
        return self

    async def __aexit__(self, *a):
        if self._s is not None:
            await self._s.close()
            self._s = None

    async def get(self, path: str, params: dict | None = None) -> dict:
        assert self._s is not None, "DydxRest not entered"
        async with self._s.get(self.env.indexer + path, params=params) as r:
            r.raise_for_status()
            return await r.json(content_type=None)

    async def markets(self) -> dict:
        return (await self.get("/perpetualMarkets")).get("markets", {})


async def load_specs_dydx(rest: DydxRest, symbols: list[str]) -> tuple[dict[str, MarketSpec], dict[str, dict]]:
    """(specs, meta) from the indexer. meta[sym]: imf, mmf, max_leverage, oracle, next_funding (fraction/h)."""
    mk = await rest.markets()
    specs, meta = {}, {}
    for s in symbols:
        m = mk.get(ticker(s))
        if m is None:
            raise EnvError(f"dYdX {rest.env.name}: market {ticker(s)} is not listed")
        if m.get("status") != "ACTIVE":
            raise EnvError(f"dYdX {rest.env.name}: {ticker(s)} status {m.get('status')!r}, not ACTIVE")
        step = m["stepSize"]
        specs[s] = MarketSpec(s, int(m["clobPairId"]), _dec(m["tickSize"]), _dec(step), float(step), 0.0, "active")
        imf, mmf = float(m["initialMarginFraction"]), float(m["maintenanceMarginFraction"])
        meta[s] = {"imf": imf, "mmf": mmf, "max_leverage": 1.0 / imf if imf > 0 else 1.0,
                   "oracle": float(m.get("oraclePrice") or 0), "next_funding": float(m.get("nextFundingRate") or 0)}
    return specs, meta


class DydxFeed:
    """Same surface as LighterFeed: books, specs, stats, connected, last_msg, on_trades, on_book, ready(), run()."""

    def __init__(self, env: DydxEnv, specs: dict[str, MarketSpec], clock: Callable[[], float] = time.time,
                 resync_s: float = 120.0):
        self.env = env
        self.specs = specs
        self.clock = clock
        self.resync_s = resync_s
        self.books = {s: Book(sp) for s, sp in specs.items()}
        self.stats: dict[str, dict] = {}
        self.connected = False
        self.last_msg = 0.0
        self.reconnects = 0
        self.uncrossed = 0
        self.on_trades: list[Callable[[str, list[Trade]], None]] = []
        self.on_book: list[Callable[[str], None]] = []
        self._seen: dict[str, set[str]] = {s: set() for s in specs}
        self._tid = 0
        self._stop = False
        self.by_ticker = {ticker(s): s for s in specs}

    # ------------------------------------------------------------------ message handling
    def _levels(self, rows) -> list[dict]:
        out = []
        for r in rows or []:
            if isinstance(r, dict):
                out.append({"price": r["price"], "size": r["size"]})
            else:
                out.append({"price": r[0], "size": r[1]})
        return out

    def _uncross(self, bk: Book, updated: str) -> None:
        """A crossed mirror: the side NOT just updated holds stale levels; drop them."""
        bk._refresh()
        while bk.bids and bk.asks and max(bk.bids) >= min(bk.asks):
            self.uncrossed += 1
            if updated == "bids":
                bk.asks.pop(min(bk.asks))
            else:
                bk.bids.pop(max(bk.bids))
            bk._dirty = True

    def handle(self, msg: dict) -> None:
        now = self.clock()
        self.last_msg = now
        sym = self.by_ticker.get(msg.get("id", ""))
        if sym is None:
            return
        ch, t, c = msg.get("channel"), msg.get("type"), msg.get("contents") or {}
        if ch == "v4_orderbook":
            bk = self.books[sym]
            if t == "subscribed":
                bk.snapshot({"bids": self._levels(c.get("bids")), "asks": self._levels(c.get("asks")), "nonce": 1}, now)
            elif t == "channel_data" and bk.nonce is not None:
                for side in ("bids", "asks"):
                    if c.get(side):
                        bk._merge(getattr(bk, side), self._levels(c[side]))
                        self._uncross(bk, side)
                bk.updated = now
            for cb in self.on_book:
                cb(sym)
        elif ch == "v4_trades":
            rows = c.get("trades") or []
            fresh = []
            seen = self._seen[sym]
            for r in rows:
                tid = str(r.get("id"))
                if tid in seen:
                    continue
                seen.add(tid)
                self._tid += 1
                fresh.append(Trade(sym, self._tid, float(r["price"]), float(r["size"]), 0,
                                   str(r.get("side", "")).upper() == "BUY", -1, -1))
            if len(seen) > 5000:
                for old in list(seen)[:2500]:
                    seen.discard(old)
            if t == "channel_data" and fresh:            # the subscribe snapshot is history
                for cb in self.on_trades:
                    cb(sym, fresh)

    def ready(self) -> bool:
        return all(b.ready for b in self.books.values())

    async def wait_ready(self, timeout: float = 30.0) -> bool:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self.ready():
                return True
            await asyncio.sleep(0.1)
        return False

    # ------------------------------------------------------------------ loops
    async def _resync(self, rest: DydxRest) -> None:
        """Every resync_s: the full book from REST replaces the mirror (catches dropped deltas); market stats too."""
        while not self._stop:
            await asyncio.sleep(self.resync_s)
            try:
                for s in self.specs:
                    ob = await rest.get(f"/orderbooks/perpetualMarket/{ticker(s)}")
                    self.books[s].snapshot({"bids": self._levels(ob.get("bids")), "asks": self._levels(ob.get("asks")),
                                            "nonce": 1}, self.clock())
                    self._uncross(self.books[s], "asks")
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("dYdX book re-sync failed: %r", e)

    async def run(self) -> None:
        backoff = 1.0
        async with DydxRest(self.env) as rest:
            rs = asyncio.create_task(self._resync(rest))
            try:
                while not self._stop:
                    try:
                        async with websockets.connect(self.env.ws, max_size=None, ping_interval=20, proxy=None) as ws:
                            self.connected = True
                            backoff = 1.0
                            for b in self.books.values():
                                b.reset()
                            for s in self.specs:
                                for chan in ("v4_orderbook", "v4_trades"):
                                    await ws.send(json.dumps({"type": "subscribe", "channel": chan, "id": ticker(s)}))
                            while not self._stop:
                                raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
                                self.handle(json.loads(raw))
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:  # noqa: BLE001 - any failure means reconnect
                        log.warning("dYdX ws down (%r); reconnect in %.0fs", e, backoff)
                    finally:
                        self.connected = False
                        for b in self.books.values():
                            b.reset()
                    if self._stop:
                        break
                    self.reconnects += 1
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 30.0)
            finally:
                rs.cancel()

    def stop(self) -> None:
        self._stop = True
