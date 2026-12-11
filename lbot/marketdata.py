"""Public Lighter market data: REST discovery plus a WebSocket feed with reconnect, keepalive and
order-book continuity checks (the SDK's WsClient has none of these).

Nothing here needs an account. For restricted regions the WS can be opened read-only
(`?readonly=true`, per the Lighter docs); a trading run must NOT use that flag.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Callable

import aiohttp
import websockets

from .envs import Env, EnvError, check_sentinels
from .markets import Book, MarketSpec

log = logging.getLogger("lbot.md")


@dataclass(frozen=True)
class Trade:
    symbol: str
    trade_id: int
    price: float
    size: float
    ts_ms: int
    taker_is_buy: bool          # is_maker_ask: the resting ask was hit by a buyer
    ask_account: int
    bid_account: int
    ask_client_id: int = 0
    bid_client_id: int = 0
    maker_fee: int = 0
    taker_fee: int = 0
    raw_type: str = "trade"


def parse_trade(symbol: str, t: dict) -> Trade:
    return Trade(symbol=symbol, trade_id=int(t.get("trade_id", 0)), price=float(t["price"]),
                 size=float(t["size"]), ts_ms=int(t.get("timestamp", 0)),
                 taker_is_buy=bool(t.get("is_maker_ask")),
                 ask_account=int(t.get("ask_account_id", -1)), bid_account=int(t.get("bid_account_id", -1)),
                 ask_client_id=int(t.get("ask_client_id", 0) or 0),
                 bid_client_id=int(t.get("bid_client_id", 0) or 0),
                 maker_fee=int(t.get("maker_fee", 0) or 0), taker_fee=int(t.get("taker_fee", 0) or 0),
                 raw_type=t.get("type", "trade"))


class Rest:
    """Minimal public-REST client. Honest about the Standard budget (60/min shared) by taking an
    optional SlidingWindow; a 429/405 is raised as RateLimited."""

    class RateLimited(Exception):
        pass

    class NoBudget(Exception):
        """Our own budget is spent: nothing was sent (not a venue 429, so not a breach)."""

    def __init__(self, base: str, limiter=None, session: aiohttp.ClientSession | None = None):
        self.base = base.rstrip("/")
        self.limiter = limiter
        self._session = session
        self._own = session is None

    async def __aenter__(self):
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        return self

    async def __aexit__(self, *a):
        await self.close()

    async def close(self):
        if self._own and self._session is not None:
            await self._session.close()
            self._session = None

    async def get(self, path: str, params: dict | None = None, headers: dict | None = None,
                  max_wait: float = 30.0):
        if self.limiter is not None:
            if not await self.limiter.acquire(1, max_wait=max_wait):
                raise Rest.NoBudget(f"no request budget for {path}")
        sess = self._session
        if sess is None:
            raise RuntimeError("Rest not entered")
        async with sess.get(self.base + path, params=params, headers=headers) as r:
            if r.status in (429, 405):
                if self.limiter is not None:
                    self.limiter.note_breach()
                raise Rest.RateLimited(f"{r.status} on {path}")
            r.raise_for_status()
            return await r.json(content_type=None)


async def load_specs(rest: Rest, env: Env, symbols: list[str], *, allow_spot: bool = False) -> dict[str, MarketSpec]:
    """Market ids and decimals come from orderBookDetails, never from code (production checklist). Spot markets
    only with allow_spot (paper): the live adapter tracks perp positions only, a spot balance would be invisible
    to the risk caps."""
    data = await rest.get("/api/v1/orderBookDetails")
    details = data.get("order_book_details", [])
    check_sentinels(env, details)
    by_sym = {d["symbol"]: d for d in details if d.get("market_type", "perp") == "perp"}
    spot = {d["symbol"]: d for d in data.get("spot_order_book_details") or [] if d.get("symbol") not in by_sym}
    for s in symbols:
        if s in spot and not allow_spot:
            raise EnvError(f"{env.name}: {s} is a spot market: paper mode only (the live adapter cannot see "
                           "spot balances, so inventory caps would not hold)")
    by_sym.update(spot)
    out: dict[str, MarketSpec] = {}
    for s in symbols:
        d = by_sym.get(s)
        if d is None:
            raise EnvError(f"{env.name}: market {s} is not listed")
        spec = MarketSpec.from_details(d)
        if spec.status != "active":
            raise EnvError(f"{env.name}: market {s} status is {spec.status!r}, not active")
        out[s] = spec
    return out


HELD_S = 10.0        # a connection must stay up this long before the next reconnect starts again from 1 s


class LighterFeed:
    """Order books, trades and market stats for a set of markets of one exchange."""

    def __init__(self, env: Env, specs: dict[str, MarketSpec], *, readonly: bool,
                 clock: Callable[[], float] = time.time):
        self.env = env
        self.specs = specs
        self.readonly = readonly
        self.clock = clock
        self.books = {s: Book(sp) for s, sp in specs.items()}
        self.by_id = {sp.market_id: s for s, sp in specs.items()}
        self.stats: dict[str, dict] = {}
        # 12 Dec audit, funding-2 (review): market_stats messages stored per market. The funding poller compares this
        # count, not id(stats[sym]): CPython hands a freed dict's address to the next one, so a live stream's
        # replacement dicts can keep one id() and look frozen
        self.stats_n: dict[str, int] = {}
        self.connected = False
        self.last_msg = 0.0
        self.reconnects = 0
        self.resyncs = 0
        self._seen_trade_ids: dict[str, set[int]] = {s: set() for s in specs}
        self.on_trades: list[Callable[[str, list[Trade]], None]] = []
        self.on_book: list[Callable[[str], None]] = []
        self._ws = None
        self._stop = False
        self._ready_event = asyncio.Event()

    # ------------------------------------------------------------------ message handling
    def handle(self, msg: dict) -> list[str]:
        """Apply one decoded WS message. Returns channels that must be re-subscribed (gap)."""
        now = self.clock()
        self.last_msg = now
        t = msg.get("type", "")
        resub: list[str] = []
        if t in ("subscribed/order_book", "update/order_book"):
            ch = msg.get("channel", "")
            try:
                mid = int(ch.split(":")[1])
            except (IndexError, ValueError):
                return resub
            sym = self.by_id.get(mid)
            if sym is None:
                return resub
            bk = self.books[sym]
            ob = msg["order_book"]
            if t == "subscribed/order_book":
                bk.snapshot(ob, now)
            elif not bk.apply(ob, now):
                self.resyncs += 1
                log.warning("order_book %s gap (begin_nonce mismatch): resubscribing", sym)
                resub.append(f"order_book/{mid}")
                return resub
            for cb in self.on_book:
                cb(sym)
        elif t in ("subscribed/trade", "update/trade"):
            ch = msg.get("channel", "")
            try:
                mid = int(ch.split(":")[1])
            except (IndexError, ValueError):
                return resub
            sym = self.by_id.get(mid)
            if sym is None:
                return resub
            fresh: list[Trade] = []
            seen = self._seen_trade_ids[sym]
            for raw in msg.get("trades", []):
                tr = parse_trade(sym, raw)
                if tr.trade_id in seen:
                    continue
                seen.add(tr.trade_id)
                fresh.append(tr)
            if len(seen) > 5000:                       # keep the dedupe set bounded
                for old in sorted(seen)[:2500]:
                    seen.discard(old)
            if t == "update/trade" and fresh:          # the snapshot is history, not news
                for cb in self.on_trades:
                    cb(sym, fresh)
        elif t in ("subscribed/market_stats", "update/market_stats"):
            ms = msg.get("market_stats") or {}
            items = ms.values() if ms and all(isinstance(v, dict) for v in ms.values()) else [ms]
            for d in items:
                try:
                    sym = self.by_id.get(int(d["market_id"]))
                except (KeyError, TypeError, ValueError):
                    continue
                if sym:
                    self.stats[sym] = d
                    self.stats_n[sym] = self.stats_n.get(sym, 0) + 1
        return resub

    def ready(self) -> bool:
        return all(b.ready for b in self.books.values())

    async def wait_ready(self, timeout: float = 30.0) -> bool:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self.ready():
                return True
            await asyncio.sleep(0.1)
        return False

    def age(self, sym: str) -> float:
        return self.clock() - self.books[sym].updated if self.books[sym].updated else 1e9

    # ------------------------------------------------------------------ connection loop
    def _url(self) -> str:
        return self.env.ws + ("?readonly=true" if self.readonly else "")

    async def run(self) -> None:
        backoff = 1.0
        while not self._stop:
            try:
                async with websockets.connect(self._url(), max_size=None, ping_interval=None, proxy=None) as ws:
                    self._ws = ws
                    self.connected = True
                    t_conn = time.monotonic()
                    for b in self.books.values():
                        b.reset()
                    for sp in self.specs.values():
                        for ch in (f"order_book/{sp.market_id}", f"trade/{sp.market_id}",
                                   f"market_stats/{sp.market_id}"):
                            await ws.send(json.dumps({"type": "subscribe", "channel": ch}))
                    last_ping = time.monotonic()
                    # 12 Dec audit, feeds-2: the idle limit runs from the last DATA frame. The server's keep-alive
                    # pings (and pongs to our own pings) kept recv() returning, so a socket whose subscriptions had
                    # died was never closed and resubscribed. Monotonic: a clock change cannot trip it
                    last_data = time.monotonic()
                    while not self._stop:
                        wait = 15.0 - (time.monotonic() - last_data)
                        try:
                            if wait <= 0:
                                raise asyncio.TimeoutError
                            raw = await asyncio.wait_for(ws.recv(), timeout=wait)
                        except asyncio.TimeoutError:
                            raise ConnectionError("no data for 15 s")
                        if backoff > 1.0 and time.monotonic() - t_conn > HELD_S:
                            # only a connection that held resets the back-off. Resetting it at the handshake
                            # meant one attempt a second for as long as the exchange accepted the socket and then
                            # closed it (11 Dec 07:37: "1000 (OK) connection rejected", 8 times in 10 s)
                            backoff = 1.0
                        msg = json.loads(raw)
                        mt = msg.get("type")
                        if mt == "ping":
                            await ws.send(json.dumps({"type": "pong"}))
                            continue
                        if mt == "pong":                 # feeds-2: the reply to our own ping is not data either
                            continue                     # (it no longer reaches handle(), so last_msg ignores it)
                        last_data = time.monotonic()
                        for ch in self.handle(msg):
                            await ws.send(json.dumps({"type": "unsubscribe", "channel": ch}))
                            await ws.send(json.dumps({"type": "subscribe", "channel": ch}))
                        if time.monotonic() - last_ping > 30:
                            await ws.send(json.dumps({"type": "ping"}))
                            last_ping = time.monotonic()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - any failure means reconnect
                log.warning("market-data ws down (%s); reconnect in %.0fs", e, backoff)
            finally:
                self.connected = False
                self._ws = None
                for b in self.books.values():
                    b.reset()
            if self._stop:
                break
            self.reconnects += 1
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    def stop(self) -> None:
        self._stop = True
