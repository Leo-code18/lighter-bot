"""Public TxFlow market data: POST /info reads and the /ws stream (l2Book snapshots + trade tape), shaped
like LighterFeed so the engine, paper exchange and reports work unchanged.

Nothing here needs an account or a key. TxFlow facts used (docs.txflow.com, read 25 Oct 2026):
  * every /info and /exchange request carries `x-api-version: 2026-08-16`;
  * instrument ids are the perpMeta `index`, sent as a numeric STRING `coin` on reads and subscriptions;
  * /ws subscribe frames repeat the channel type at the top level, and the client must ping every 10 s
    (a silent socket is closed after ~16 s); pongs are {"method":"PONG"};
  * l2Book pushes a full snapshot each server tick; trades carry the taker side and [taker, maker].
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from typing import Callable

import aiohttp
import websockets

from .envs import Env, EnvError, check_sentinels
from .marketdata import Trade
from .markets import Book, MarketSpec

log = logging.getLogger("lbot.txmd")
API_VERSION = "2026-08-16"


class TxRest:
    """POST-based /info client (and /exchange for the live adapter). 429 -> RateLimited."""

    class RateLimited(Exception):
        pass

    class Error(Exception):
        pass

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

    async def post(self, path: str, body: dict, *, raw: bool = False):
        if self.limiter is not None:
            await self.limiter.acquire(1)
        if self._session is None:
            raise RuntimeError("TxRest not entered")
        headers = {"Content-Type": "application/json", "x-api-version": API_VERSION}
        async with self._session.post(self.base + path, data=json.dumps(body), headers=headers) as r:
            if r.status == 429:
                try:
                    ra = max(0.0, float(r.headers.get("Retry-After") or 1.0))
                except ValueError:
                    ra = 1.0
                ra = min(ra, 5.0)                     # a huge or broken header must not block cancels for long
                if self.limiter is not None:
                    self.limiter.note_breach(ra)
                exc = TxRest.RateLimited(f"429 on {path}")
                exc.retry_after = ra                  # a TxFlow 429 is a per-second bucket, not a firewall ban
                raise exc
            d = await r.json(content_type=None)
            if raw:
                return r.status, d
            if r.status >= 400:
                raise TxRest.Error(f"HTTP {r.status} on {path}: {str(d)[:200]}")
            return d

    async def info(self, body: dict):
        d = await self.post("/info", body)
        if not d.get("success", False):
            raise TxRest.Error(f"/info {body.get('type')}: {d.get('code')} {d.get('message')}")
        return d.get("data")

    async def get(self, path: str, params: dict | None = None, headers: dict | None = None):
        """Compatibility shim for code written against the Lighter Rest client (tests, selftest)."""
        raise NotImplementedError("TxFlow reads are POST /info")


def _dec(step: str) -> int:
    """'0.01' -> 2; '1' -> 0. TxFlow ticks and size steps are powers of ten (checked at load)."""
    x = float(step)
    d = -int(round(math.log10(x)))
    if abs(10 ** -d - x) > 1e-12 * max(1.0, x):
        raise EnvError(f"tick/step {step} is not a power of ten; MarketSpec cannot represent it")
    return d


async def load_specs_txflow(rest: TxRest, env: Env, symbols: list[str]) -> dict[str, MarketSpec]:
    data = await rest.info({"type": "perpMeta", "includeDelisted": False})
    uni = data.get("universe", [])
    check_sentinels(env, uni)
    by_base = {u["baseCurrency"]: u for u in uni if str(u.get("name", "")).endswith("-USDC")}
    out: dict[str, MarketSpec] = {}
    for s in symbols:
        u = by_base.get(s)
        if u is None:
            raise EnvError(f"{env.name}: market {s}-USDC is not listed")
        if u.get("haltTrading") or u.get("delisted"):
            raise EnvError(f"{env.name}: market {s}-USDC is halted or delisted")
        if u.get("onlyIsolated"):
            raise EnvError(f"{env.name}: {s}-USDC is isolated-only; the bot runs cross margin")
        size_dec = int(u["szDecimals"])
        out[s] = MarketSpec(s, int(u["index"]), _dec(u["priceTick"]), size_dec,
                            float(u.get("basePrecision") or 10 ** -size_dec), 1.0, "active")
    return out


class TxFlowFeed:
    """Same surface as LighterFeed: books, specs, stats, on_trades, on_book, ready(), wait_ready(), run()."""

    def __init__(self, env: Env, specs: dict[str, MarketSpec], *, readonly: bool = True,
                 clock: Callable[[], float] = time.time, user: str | None = None):
        self.env = env
        self.specs = specs
        self.readonly = readonly
        self.clock = clock
        self.user = user                        # live adapter: also stream this account's own trades
        self.books = {s: Book(sp) for s, sp in specs.items()}
        self.by_id = {sp.market_id: s for s, sp in specs.items()}
        self.stats: dict[str, dict] = {}
        self.connected = False
        self.last_msg = 0.0
        self.reconnects = 0
        self.resyncs = 0
        self._nonce = 0
        self._seen: dict[str, set[int]] = {s: set() for s in specs}
        self._warm: dict[str, bool] = {s: False for s in specs}
        self.on_trades: list[Callable[[str, list[Trade]], None]] = []
        self.on_book: list[Callable[[str], None]] = []
        self.on_raw: list[Callable[[dict], None]] = []    # live adapter taps account channels here
        self._stop = False

    # ------------------------------------------------------------------ message handling
    def _sym(self, d: dict) -> str | None:
        for k in ("id", "instrumentId", "asset"):
            v = d.get(k)
            if v is not None:
                try:
                    return self.by_id.get(int(v))
                except (TypeError, ValueError):
                    pass
        try:
            return self.by_id.get(int(d.get("coin")))
        except (TypeError, ValueError):
            return None

    def handle(self, msg: dict) -> None:
        now = self.clock()
        self.last_msg = now
        ch = msg.get("channel")
        data = msg.get("data")
        if ch == "l2Book" and isinstance(data, dict):
            sym = self._sym(data)
            if sym is None:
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
                sym = self._sym(t)
                if sym is None:
                    continue
                tid = int(t.get("tid", 0))
                seen = self._seen[sym]
                if tid in seen:
                    continue
                seen.add(tid)
                users = t.get("users") or ["", ""]
                taker, maker = (users + ["", ""])[:2]
                buy = t.get("side") == "B"
                per.setdefault(sym, []).append(Trade(
                    symbol=sym, trade_id=tid, price=float(t["px"]), size=float(t["sz"]),
                    ts_ms=int(t.get("time", 0)), taker_is_buy=buy,
                    ask_account=maker if buy else taker, bid_account=taker if buy else maker,
                    maker_fee=t.get("makerFee"), taker_fee=t.get("takerFee"), raw_type="trade"))
            for sym, trs in per.items():
                if len(self._seen[sym]) > 5000:
                    for old in sorted(self._seen[sym])[:2500]:
                        self._seen[sym].discard(old)
                if not self._warm[sym]:          # the first push after (re)subscribing may replay history
                    self._warm[sym] = True
                    continue
                for cb in self.on_trades:
                    cb(sym, trs)
        elif ch == "activeAssetCtx" and isinstance(data, dict):
            sym = self._sym(data)
            if sym:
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

    # ------------------------------------------------------------------ connection loop
    def subscriptions(self) -> list[dict]:
        subs = []
        for sp in self.specs.values():
            c = str(sp.market_id)
            subs.append({"type": "l2Book", "coin": c})
            subs.append({"type": "trades", "coin": c})
            subs.append({"type": "activeAssetCtx", "coin": c})
        return subs

    async def run(self) -> None:
        backoff = 1.0
        while not self._stop:
            t_up = None
            try:
                async with websockets.connect(self.env.ws, max_size=None, ping_interval=None,
                                              proxy=None) as ws:   # never via a proxy (TxFlow Terms 1.4)
                    self.connected = True
                    self.last_msg = self.clock()          # a fresh socket gets its own 20 s of grace
                    t_up = time.monotonic()
                    for b in self.books.values():
                        b.reset()
                    self._warm = {s: False for s in self.specs}
                    for sub in self.subscriptions():
                        await ws.send(json.dumps({"method": "subscribe", "type": sub["type"], "subscription": sub}))
                    last_ping = time.monotonic()
                    while not self._stop:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                        except asyncio.TimeoutError:
                            raw = None
                        if time.monotonic() - last_ping >= 9.0:        # TxFlow closes a silent client at ~16 s
                            await ws.send(json.dumps({"method": "ping"}))
                            last_ping = time.monotonic()
                        if raw is None:
                            if self.clock() - self.last_msg > 20.0:
                                raise ConnectionError("no data for 20 s")
                            continue
                        msg = json.loads(raw)
                        if msg.get("method") == "PONG" or msg.get("channel") == "pong":
                            continue
                        if msg.get("type") == "error":
                            log.warning("txflow ws error frame: %s", str(msg)[:200])
                            continue
                        self.handle(msg)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("txflow market-data ws down (%s); reconnect in %.0fs", e, backoff)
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
