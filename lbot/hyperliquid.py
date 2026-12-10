"""Hyperliquid, the hedge venue: networks, specs, price rules, the public /info client and a market-data
feed shaped like LighterFeed (books, specs, stats, on_book, ready, run) so PaperExchange works unchanged.

Nothing here needs an account or a key. Hyperliquid facts used (hyperliquid.gitbook.io, read 25 Oct 2026):
  * perps: price <= 5 significant figures and <= (6 - szDecimals) decimals; integer prices always valid;
    sizes round to szDecimals; an order must be worth >= $10;
  * funding is paid every hour; `funding` in asset contexts is a FRACTION per hour (TxFlow publishes percent);
  * /ws: send {"method":"ping"} at least every 60 s (we use 30 s); 10 connections and 1000 subscriptions per IP;
  * REST: 1200 weight per minute per IP (most /info reads weigh 20, an /exchange action 1 + floor(n/40)).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Callable

import aiohttp
import websockets

from .envs import EnvError
from .marketdata import Trade
from .markets import Book, MarketSpec

log = logging.getLogger("lbot.hl")
MAX_DECIMALS_PERP = 6
MIN_ORDER_USD = 10.0
HEADERS = {"Content-Type": "application/json", "User-Agent": "lbot-dn/1"}


@dataclass(frozen=True)
class HlEnv:
    name: str
    rest: str
    ws: str
    real_money: bool
    mainnet: bool               # signing: phantom-agent source "a" (mainnet) or "b" (testnet)
    maker_fee_bps: float = 1.5  # base tier (docs: 0.015% / 0.045%)
    taker_fee_bps: float = 4.5


HL_ENVS: dict[str, HlEnv] = {
    "hl": HlEnv("hl", "https://api.hyperliquid.xyz", "wss://api.hyperliquid.xyz/ws", True, True),
    "hl_testnet": HlEnv("hl_testnet", "https://api.hyperliquid-testnet.xyz",
                        "wss://api.hyperliquid-testnet.xyz/ws", False, False),
}


def get_hl_env(name: str) -> HlEnv:
    try:
        return HL_ENVS[name]
    except KeyError:
        raise EnvError(f"unknown hedge env {name!r}; choose one of {sorted(HL_ENVS)}") from None


def price_decimals(sz_decimals: int) -> int:
    return MAX_DECIMALS_PERP - sz_decimals


def round_px(px: float, sz_decimals: int, up: bool) -> float:
    """A valid Hyperliquid perp price: <= 5 significant figures, <= 6 - szDecimals decimals. `up` rounds
    toward +inf (a sell limit that must not be worse than px rounds DOWN, i.e. up=False: callers decide)."""
    if px <= 0:
        raise ValueError("price must be positive")
    d = Decimal(repr(px))
    mode = ROUND_CEILING if up else ROUND_FLOOR
    if d >= 100_000:                                   # integer prices are always valid
        return float(d.quantize(Decimal(1), rounding=mode))
    exp = math.floor(math.log10(px))
    sig_dec = max(0, 4 - exp)                          # decimals that keep 5 significant figures
    dec = min(sig_dec, price_decimals(sz_decimals))
    return float(d.quantize(Decimal(1).scaleb(-dec), rounding=mode))


def round_sz(sz: float, sz_decimals: int) -> float:
    q = Decimal(1).scaleb(-sz_decimals)
    return float(Decimal(repr(sz)).quantize(q, rounding=ROUND_FLOOR))


class HlRest:
    """POST /info (and /exchange for the order adapter). 429 -> RateLimited."""

    class RateLimited(Exception):
        pass

    class Error(Exception):
        pass

    def __init__(self, base: str, limiter=None, session: aiohttp.ClientSession | None = None,
                 timeout_s: float = 10.0):
        self.base = base.rstrip("/")
        self.limiter = limiter
        self._session = session
        self._own = session is None
        self.timeout_s = timeout_s

    async def __aenter__(self):
        if self._session is None:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout_s))
        return self

    async def __aexit__(self, *a):
        await self.close()

    async def close(self):
        if self._own and self._session is not None:
            await self._session.close()
            self._session = None

    async def post(self, path: str, body: dict, weight: int = 20):
        if self.limiter is not None:
            await self.limiter.acquire(weight)
        if self._session is None:
            raise RuntimeError("HlRest not entered")
        async with self._session.post(self.base + path, data=json.dumps(body), headers=HEADERS) as r:
            if r.status == 429:
                if self.limiter is not None:
                    self.limiter.note_breach(60.0)
                raise HlRest.RateLimited(f"429 on {path}")
            if r.status >= 500:
                raise HlRest.Error(f"HTTP {r.status} on {path}")
            d = await r.json(content_type=None)
            if r.status >= 400:
                raise HlRest.Error(f"HTTP {r.status} on {path}: {str(d)[:200]}")
            return d

    async def info(self, body: dict, weight: int = 20):
        return await self.post("/info", body, weight)


async def load_specs_hl(rest: HlRest, symbols: list[str]) -> dict[str, MarketSpec]:
    """MarketSpec per symbol: market_id = the asset index orders carry; price_dec = 6 - szDecimals (the finest
    decimals a price may have; round_px also applies the 5-significant-figure rule)."""
    meta = await rest.info({"type": "meta"})
    uni = meta.get("universe", [])
    out: dict[str, MarketSpec] = {}
    for s in symbols:
        idx = next((i for i, a in enumerate(uni) if a.get("name") == s), None)
        if idx is None:
            raise EnvError(f"hyperliquid: perp {s} is not listed")
        a = uni[idx]
        if a.get("isDelisted"):
            raise EnvError(f"hyperliquid: perp {s} is delisted")
        szd = int(a["szDecimals"])
        out[s] = MarketSpec(s, idx, price_decimals(szd), szd, 10.0 ** -szd, MIN_ORDER_USD, "active")
    return out


class HlFeed:
    """Public Hyperliquid books over /ws (l2Book snapshots), with the LighterFeed surface the paper exchange
    and the strategy read: books, specs, stats, on_book, on_trades, ready(), wait_ready(), age(), run()."""

    def __init__(self, env: HlEnv, specs: dict[str, MarketSpec], clock: Callable[[], float] = time.time):
        self.env = env
        self.specs = specs
        self.clock = clock
        self.books = {s: Book(sp) for s, sp in specs.items()}
        self.stats: dict[str, dict] = {}
        self.connected = False
        self.last_msg = 0.0
        self.reconnects = 0
        self._nonce = 0
        self.on_trades: list[Callable] = []            # paper: resting maker hedges fill only on real trades
        self._tids: set[int] = set()
        self.on_book: list[Callable[[str], None]] = []
        self.on_raw: list[Callable[[dict], None]] = []
        self._stop = False

    def handle(self, msg: dict) -> None:
        now = self.clock()
        self.last_msg = now
        ch, data = msg.get("channel"), msg.get("data")
        if ch == "l2Book" and isinstance(data, dict):
            sym = data.get("coin")
            if sym not in self.books:
                return
            levels = data.get("levels") or [[], []]
            bids = [{"price": lv["px"], "size": lv["sz"]} for lv in (levels[0] if levels else [])]
            asks = [{"price": lv["px"], "size": lv["sz"]} for lv in (levels[1] if len(levels) > 1 else [])]
            self._nonce += 1
            self.books[sym].snapshot({"bids": bids, "asks": asks, "nonce": self._nonce}, now)
            for cb in self.on_book:
                cb(sym)
        elif ch == "trades" and isinstance(data, list):
            per: dict[str, list[Trade]] = {}
            for t in data:
                sym, tid = t.get("coin"), int(t.get("tid", 0))
                if sym not in self.specs or tid in self._tids:
                    continue
                self._tids.add(tid)
                users = (t.get("users") or ["", ""]) + ["", ""]
                # `side` is the TAKER's side ("B" printed at the ask in a 25 Oct sample of 82 trades)
                per.setdefault(sym, []).append(Trade(
                    symbol=sym, trade_id=tid, price=float(t["px"]), size=float(t["sz"]), ts_ms=int(t.get("time", 0)),
                    taker_is_buy=t.get("side") == "B", ask_account=users[1], bid_account=users[0]))
            if len(self._tids) > 20000:
                self._tids = set(sorted(self._tids)[-10000:])
            for sym, trs in per.items():
                for cb in self.on_trades:
                    cb(sym, trs)
        elif ch == "activeAssetCtx" and isinstance(data, dict):
            sym = data.get("coin")
            if sym in self.specs:
                self.stats[sym] = data
        for cb in self.on_raw:
            cb(msg)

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

    def subscriptions(self) -> list[dict]:
        subs = []
        for s in self.specs:
            subs.append({"type": "l2Book", "coin": s})
            subs.append({"type": "trades", "coin": s})
            subs.append({"type": "activeAssetCtx", "coin": s})
        return subs

    async def run(self) -> None:
        backoff = 1.0
        while not self._stop:
            t_up = None
            try:
                async with websockets.connect(self.env.ws, max_size=None, ping_interval=None, proxy=None,
                                              user_agent_header=HEADERS["User-Agent"]) as ws:
                    self.connected = True
                    t_up = time.monotonic()
                    for b in self.books.values():
                        b.reset()
                    for sub in self.subscriptions():
                        await ws.send(json.dumps({"method": "subscribe", "subscription": sub}))
                    last_ping = time.monotonic()
                    while not self._stop:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                        except asyncio.TimeoutError:
                            raw = None
                        if time.monotonic() - last_ping >= 30.0:          # server drops a client silent 60 s
                            await ws.send(json.dumps({"method": "ping"}))
                            last_ping = time.monotonic()
                        if raw is None:
                            if self.clock() - self.last_msg > 20.0:
                                raise ConnectionError("no data for 20 s")
                            continue
                        msg = json.loads(raw)
                        if msg.get("channel") in ("pong", "subscriptionResponse"):
                            continue
                        if msg.get("channel") == "error":
                            log.warning("hyperliquid ws error frame: %s", str(msg)[:200])
                            continue
                        self.handle(msg)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("hyperliquid market-data ws down (%s); reconnect in %.0fs", e, backoff)
            finally:
                self.connected = False
                for b in self.books.values():
                    b.reset()
            if self._stop:
                break
            self.reconnects += 1
            if t_up is not None and time.monotonic() - t_up > 10.0:
                backoff = 1.0      # only a connection that held resets the back-off (see marketdata.HELD_S)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    def stop(self) -> None:
        self._stop = True
