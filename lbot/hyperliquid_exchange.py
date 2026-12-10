"""Hyperliquid order adapter (the hedge leg, testnet and live) and its signer.

Keys: an API ("agent") wallet that Jenson creates in the Hyperliquid app and approves for his account. The bot
reads only the agent's private key and the ACCOUNT address from .env (HL_ENV, HL_ACCOUNT_ADDRESS,
HL_AGENT_PRIVATE_KEY); the account's own wallet key never comes near it. Agent wallets only sign trading
actions (docs: "API wallets are only used to sign").

Signing (Hyperliquid "L1 action", same scheme as the official SDK, checked against its published test vectors
in tests/test_dn_hyperliquid.py): msgpack(action) + nonce (8 bytes BE) + vault flag (+ expiresAfter) ->
keccak -> EIP-712 `Agent{source, connectionId}` in domain Exchange/1/1337, source "a" mainnet, "b" testnet.

What the pair uses: IOC orders (hedges, unwinds), cancels by client id, leverage per market. Every order
carries `expiresAfter` = nonce + 5 s, so a request that timed out can never execute later than that: an unknown
outcome is settled by asking orderStatus once the window has passed.

Positions: the last quiet REST snapshot + WebSocket fills since (dedup by tid) + fills the /exchange response
reported that the WebSocket has not shown yet. Reconcile adopts the REST position only when nothing is in
flight, so a fill is never counted twice.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from decimal import Decimal
from pathlib import Path
from typing import Callable

import aiohttp
import msgpack
import websockets
from dotenv import dotenv_values
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_hex

from . import config as core
from .envs import EnvError
from .exchange import Exchange, OpResult, SubmitReport
from .hyperliquid import HEADERS, HL_ENVS, HlEnv, HlRest, round_sz
from .markets import MarketSpec
from .orders import Approved, Cancel, CancelAll, Fill, LiveOrder, Modify, Place
from .ratelimit import SlidingWindow

log = logging.getLogger("lbot.hlx")
EXPIRES_MS = 5_000


# ---------------------------------------------------------------------------------------------- creds

class HlCreds:
    """The ACCOUNT address (public) and the AGENT key (signs trades only). repr/str never show the key."""
    __slots__ = ("env", "account", "_agent_pk")

    def __init__(self, env: str, account: str, agent_private_key: str):
        self.env = env
        self.account = account.lower()
        self._agent_pk = agent_private_key

    def signer(self):
        """The eth_account signer for the agent key (the key string itself never leaves this object)."""
        return Account.from_key(self._agent_pk)

    def register_secret(self) -> None:
        """Teach the log/journal filter the key, so it is scrubbed wherever it might appear."""
        core.SecretFilter.register(self._agent_pk)

    def __repr__(self) -> str:
        return f"HlCreds(env={self.env!r}, account={self.account!r}, agent_key=<hidden>)"

    __str__ = __repr__


def load_hl_creds(root: Path | None = None) -> HlCreds:
    """Read .env WITHOUT touching os.environ (child processes and crash dumps never see the key)."""
    root = Path(root) if root else core.ROOT
    vals = dotenv_values(root / ".env")
    env = (vals.get("HL_ENV") or "").strip()
    acct = (vals.get("HL_ACCOUNT_ADDRESS") or "").strip()
    pk = (vals.get("HL_AGENT_PRIVATE_KEY") or "").strip()
    if not (env and acct and pk):
        raise core.ConfigError("missing Hyperliquid credentials: .env needs HL_ENV, HL_ACCOUNT_ADDRESS and "
                               "HL_AGENT_PRIVATE_KEY (docs/delta-neutral-testnet.md)")
    if env not in HL_ENVS:
        raise core.ConfigError(f"HL_ENV={env!r} is not one of {sorted(HL_ENVS)}")
    if not (acct.startswith("0x") and len(acct) == 42):
        raise core.ConfigError("HL_ACCOUNT_ADDRESS must be the 0x ACCOUNT address (not the agent's)")
    try:
        agent = Account.from_key(pk).address.lower()
    except Exception:  # noqa: BLE001 - never echo the key
        raise core.ConfigError("HL_AGENT_PRIVATE_KEY is not a valid private key") from None
    if agent == acct.lower():
        raise core.ConfigError("HL_AGENT_PRIVATE_KEY belongs to the account itself: use an API (agent) wallet, "
                               "never the account's own key")
    return HlCreds(env, acct, pk)


# ---------------------------------------------------------------------------------------------- signing

def float_to_wire(x: float) -> str:
    """The SDK's wire format: <= 8 decimals, no trailing zeros, refuses values that would round."""
    rounded = f"{x:.8f}"
    if abs(float(rounded) - x) >= 1e-12:
        raise ValueError(f"float_to_wire would round {x}")
    if rounded == "-0":
        rounded = "0"
    return f"{Decimal(rounded).normalize():f}"


def cloid_hex(cid: int) -> str:
    if not 0 <= cid < 2 ** 128:
        raise ValueError("cid out of the 128-bit cloid range")
    return f"0x{cid:032x}"


def action_hash(action: dict, vault: str | None, nonce: int, expires_after: int | None) -> bytes:
    data = msgpack.packb(action)
    data += nonce.to_bytes(8, "big")
    if vault is None:
        data += b"\x00"
    else:
        data += b"\x01" + bytes.fromhex(vault[2:] if vault.startswith("0x") else vault)
    if expires_after is not None:
        data += b"\x00" + expires_after.to_bytes(8, "big")
    return keccak(data)


def l1_payload(connection_id: bytes, mainnet: bool) -> dict:
    return {
        "domain": {"chainId": 1337, "name": "Exchange", "verifyingContract": "0x" + "00" * 20, "version": "1"},
        "types": {
            "Agent": [{"name": "source", "type": "string"}, {"name": "connectionId", "type": "bytes32"}],
            "EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                             {"name": "chainId", "type": "uint256"},
                             {"name": "verifyingContract", "type": "address"}],
        },
        "primaryType": "Agent",
        "message": {"source": "a" if mainnet else "b", "connectionId": connection_id},
    }


def sign_l1_action(wallet, action: dict, vault: str | None, nonce: int, expires_after: int | None,
                   mainnet: bool) -> dict:
    h = action_hash(action, vault, nonce, expires_after)
    signed = wallet.sign_message(encode_typed_data(full_message=l1_payload(h, mainnet)))
    return {"r": to_hex(signed.r), "s": to_hex(signed.s), "v": signed.v}


def order_wire(asset: int, is_buy: bool, px: float, sz: float, reduce_only: bool, tif: str,
               cloid: str | None) -> dict:
    w = {"a": asset, "b": is_buy, "p": float_to_wire(px), "s": float_to_wire(sz), "r": reduce_only,
         "t": {"limit": {"tif": tif}}}
    if cloid is not None:
        w["c"] = cloid
    return w


TIF = {"ioc": "Ioc", "post_only": "Alo", "gtc": "Gtc"}


# ---------------------------------------------------------------------------------------------- adapter

class HlExchange(Exchange):
    name = "hyperliquid"

    def __init__(self, *, env: HlEnv, creds: HlCreds, specs: dict[str, MarketSpec], feed, cfg: dict, mode: str,
                 live_ok: bool, session: aiohttp.ClientSession | None = None, clock: Callable[[], float] = time.time,
                 poster: Callable | None = None):
        if env.real_money and not live_ok:
            raise EnvError("the Hyperliquid adapter refuses a real-money env unless the live path built it")
        if creds.env != env.name:
            raise EnvError(f"credentials are for {creds.env!r}, adapter env is {env.name!r}")
        self.env, self.specs, self.feed, self.cfg, self.mode, self.clock = env, specs, feed, cfg, mode, clock
        self.account = creds.account
        self._wallet = creds.signer()
        self.agent = self._wallet.address.lower()
        self.by_asset = {sp.market_id: s for s, sp in specs.items()}
        self.maker_fee_bps, self.taker_fee_bps = env.maker_fee_bps, env.taker_fee_bps
        self.limiter = SlidingWindow(600)                  # weight per minute; the venue allows 1200 per IP
        self.rest = HlRest(env.rest, limiter=None, session=session)
        self._poster = poster                              # tests inject the /exchange and /info transport
        self.orders: dict[int, LiveOrder] = {}
        self.pos: dict[str, float] = {s: 0.0 for s in specs}
        # fills the /exchange response reported, oid -> (sym, signed units, local time, avg px); the WebSocket
        # usually confirms them within a second (then they leave), a REST adoption absorbs the rest
        self._resp_filled: dict[int, tuple[str, float, float, float]] = {}
        self._ws_by_oid: dict[int, float] = {}                        # oid -> |units| seen on the WebSocket
        self._booked_resp: dict[int, float] = {}       # oid -> units booked to the ledger at adoption (audit-2 N11)
        self._oid_cid: dict[int, int] = {}
        self._tids: set[int] = set()
        self._unknown: dict[int, float] = {}               # cid -> expiresAfter (s) of an unknown-outcome send
        self._adopt_ms: int | None = None                  # chain time of the last adopted REST position
        self._force_adopt = False                          # an unknown order settled as filled: adopt next read
        self._need_adopt = True                            # after (re)connecting the account stream
        self._equity_at: tuple[float, dict[str, float], dict[str, float]] | None = None  # value, mids, positions
        self._liq_px: dict[str, float | None] = {}
        self._state_at = 0.0
        self._last_fill_at = 0.0
        self._ws_connected = False
        self._nonce = 0
        self.fatal: str | None = None
        self.approver: Callable | None = None
        self.halt_check: Callable[[], tuple | None] | None = None
        self.max_approval_age_s = 2.0
        self.send_timeout_s = 4.0                         # the safety loop must not sit in one send
        self.max_skew_ms = 2500
        self._tasks: list[asyncio.Task] = []
        self._lock = asyncio.Lock()
        self.on_fill = None
        self.on_order_event = None

    # ------------------------------------------------------------------ transport
    async def _post(self, path: str, body: dict, weight: int = 20):
        if self._poster is not None:
            return await self._poster(path, body)
        await self.limiter.acquire(weight)
        return await self.rest.post(path, body, weight)

    async def _info(self, body: dict, weight: int = 20):
        return await self._post("/info", body, weight)

    def _next_nonce(self) -> int:
        self._nonce = max(self._nonce + 1, int(self.clock() * 1000))
        return self._nonce

    async def _exchange(self, action: dict, expires: bool = True):
        nonce = self._next_nonce()
        exp = nonce + EXPIRES_MS if expires else None
        sig = sign_l1_action(self._wallet, action, None, nonce, exp, self.env.mainnet)
        body = {"action": action, "nonce": nonce, "signature": sig, "vaultAddress": None}
        if exp is not None:
            body["expiresAfter"] = exp
        return await self._post("/exchange", body, 1), exp

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self._poster is None:
            await self.rest.__aenter__()
        st = await self._reconcile(force=True)
        t = st.get("time")
        if t:                                                # expiresAfter and nonces need a sane clock (L8)
            skew = self.clock() * 1000 - float(t)
            if abs(skew) > self.max_skew_ms:
                raise EnvError(f"local clock is {skew / 1000:+.1f} s off Hyperliquid's: fix the PC clock first")
        if not self._equity_at or self._equity_at[0] <= 0:
            raise EnvError("Hyperliquid perp account value is 0: deposit, or move USDC from spot to perps")
        await self._clear_orphans()
        await self._set_leverage()
        if self._poster is None:
            self._tasks = [asyncio.create_task(self._ws_loop(), name="hl-account-ws"),
                           asyncio.create_task(self._reconcile_loop(), name="hl-reconcile")]
        else:
            self._need_adopt = False
        log.info("hyperliquid %s ready: account %s, agent %s, positions %s", self.env.name, self.account,
                 self.agent, {s: u for s, u in self.pos.items() if u})

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._poster is None:
            await self.rest.close()

    async def _clear_orphans(self) -> None:
        """Resting orders left on our markets by an earlier run are cancelled through the gate; if they cannot
        be cancelled the adapter refuses to start (orders the gate cannot see must not exist, audit L7)."""
        rows = await self._info({"type": "frontendOpenOrders", "user": self.account})
        mine = [r for r in rows or [] if r.get("coin") in self.specs]
        if not mine:
            return
        if self.approver is None:
            raise RuntimeError("HlExchange.approver (risk.approve) is not wired")
        self.approver(CancelAll(None))                       # the gate always approves cancels; this records it
        cancels = [{"a": self.specs[r["coin"]].market_id, "o": int(r["oid"])} for r in mine]
        resp, _ = await self._exchange({"type": "cancel", "cancels": cancels})
        if resp.get("status") != "ok":
            raise EnvError(f"could not cancel {len(cancels)} orphan Hyperliquid order(s): {str(resp)[:160]}")
        log.warning("cancelled %d orphan Hyperliquid order(s) at start", len(cancels))

    async def _set_leverage(self) -> None:
        if self.halt_check and self.halt_check():
            log.warning("hyperliquid leverage not set: halted (%s)", self.halt_check()[0])
            return
        lev = int(self.cfg["dn"]["exchange_leverage"])
        for s, sp in self.specs.items():
            try:
                resp, _ = await self._exchange({"type": "updateLeverage", "asset": sp.market_id, "isCross": True,
                                                "leverage": lev}, expires=False)
                if resp.get("status") != "ok":
                    log.warning("hyperliquid leverage %s %dx refused: %s", s, lev, str(resp)[:160])
            except Exception as e:  # noqa: BLE001 - not fatal: the bot's own leverage cap binds anyway
                log.warning("hyperliquid leverage %s: %s", s, e)

    # ------------------------------------------------------------------ account state
    async def _reconcile(self, force: bool = False) -> dict:
        """Read the venue's position and margin. The bot adopts the venue's positions when it is safe to:
        nothing being sent right now and no response fill that arrived after this read was requested (the read
        might or might not contain it). A position adopted at chain time T makes every WebSocket fill stamped
        <= T count for the ledger only, so nothing is counted twice (audit M3)."""
        self._expire_iocs()
        await self._settle_unknown()
        t_req = self.clock()
        sending = any(o.status == "pending" for o in self.orders.values())
        st = await self._info({"type": "clearinghouseState", "user": self.account}, 2)
        rest_pos = {s: 0.0 for s in self.specs}
        liq: dict[str, float | None] = {}
        for ap in st.get("assetPositions", []):
            p = ap.get("position", {})
            s = p.get("coin")
            if s in self.specs:
                rest_pos[s] = float(p.get("szi") or 0.0)
                lp = p.get("liquidationPx")
                liq[s] = float(lp) if lp not in (None, "") else None
        late = any(at > t_req for (_, _, at, _) in self._resp_filled.values())
        moved = self._last_fill_at > t_req or any(o.created > t_req for o in self.orders.values())
        safe = not sending and not late and not moved and not self._unknown
        has_time = st.get("time") is not None
        adopt = force or (safe and (self._force_adopt or self._need_adopt or has_time
                                    or self.clock() - self._last_fill_at > 3.0))
        if adopt:
            drift = {s: (round(self.pos_units(s), 8), rest_pos[s]) for s in self.specs
                     if abs(self.pos_units(s) - rest_pos[s]) > 1e-9}
            if drift and not force:
                log.warning("hyperliquid position drift (bot, venue): %s; adopting the venue's", drift)
            for oid, (s, signed, at, px) in list(self._resp_filled.items()):
                rest = abs(signed) - self._ws_by_oid.get(oid, 0.0)
                if rest > 1e-12 and self.on_fill:            # never confirmed on the stream: book it for the ledger
                    self._booked_resp[oid] = self._booked_resp.get(oid, 0.0) + rest
                    self.on_fill(Fill(s, signed < 0, px, rest, self.clock(), self._oid_cid.get(oid, 0),
                                      fee_usd=rest * px * self.taker_fee_bps / 1e4, maker=False,
                                      mid=self.feed.books[s].mid))
                del self._resp_filled[oid]
            self.pos = rest_pos
            self._adopt_ms = int(st["time"]) if has_time else int(self.clock() * 1000)
            self._force_adopt = self._need_adopt = False
        self._liq_px = liq
        ms = st.get("marginSummary") or st.get("crossMarginSummary") or {}
        self._equity_at = (float(ms.get("accountValue", 0.0)), {s: self.feed.books[s].mid or 0.0 for s in self.specs},
                           dict(rest_pos))
        self._state_at = self.clock()
        return st

    def _expire_iocs(self) -> None:
        """An IOC never rests: one still tracked well past its expiresAfter is a ghost (audit H2)."""
        now = self.clock()
        for cid, o in list(self.orders.items()):
            if o.tif == "ioc" and now - o.created > EXPIRES_MS / 1000 + 10 and cid not in self._unknown:
                log.warning("dropping ghost IOC %s on %s (%.0f s old); the next read adopts the venue's position",
                            cid, o.symbol, now - o.created)
                self.orders.pop(cid, None)
                self._force_adopt = True

    async def _settle_unknown(self) -> None:
        """After an unknown outcome, once its expiresAfter has passed, ask the venue what happened. Only `open`
        (or `triggered`) keeps a resting order; every other answer is final. A fill makes the next read adopt
        the venue's position (audit H2, M3)."""
        now = self.clock()
        for cid, exp_s in list(self._unknown.items()):
            if now < exp_s + 2.0:
                continue
            try:
                d = await self._info({"type": "orderStatus", "user": self.account, "oid": cloid_hex(cid)}, 2)
            except Exception as e:  # noqa: BLE001
                log.warning("orderStatus %s: %s", cid, e)
                if now > exp_s + 10.0:                       # past its expiry it can no longer execute: let the
                    self.orders.pop(cid, None)               # venue's position say what happened (audit-2 N1)
                    self._unknown.pop(cid, None)
                    self._force_adopt = True
                    log.warning("unknown-outcome order %s: orderStatus unavailable; adopting the venue's position",
                                cid)
                continue
            st = (d.get("order") or {}).get("status") if d.get("status") == "order" else d.get("status")
            o = self.orders.get(cid)
            if st in ("open", "triggered") and o is not None and o.tif != "ioc":
                o.status = "open"
            else:
                self.orders.pop(cid, None)
                if st == "filled":
                    self._force_adopt = True
                log.warning("unknown-outcome order %s settled: %s", cid, st)
            self._unknown.pop(cid, None)

    async def _reconcile_loop(self) -> None:
        while True:
            busy = self._need_adopt or self._force_adopt or bool(self._unknown)
            await asyncio.sleep(1.0 if busy else 15.0)       # an unknown outcome is settled within seconds (N1)
            try:
                await self._reconcile()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("hyperliquid reconcile failed: %s", e)

    async def _ws_loop(self) -> None:
        backoff = 1.0
        while True:
            t_up = None
            try:
                async with websockets.connect(self.env.ws, max_size=None, ping_interval=None, proxy=None,
                                              user_agent_header=HEADERS["User-Agent"]) as ws:
                    for t in ("userFills", "orderUpdates"):
                        await ws.send(json.dumps({"method": "subscribe",
                                                  "subscription": {"type": t, "user": self.account}}))
                    self._ws_connected = True
                    t_up = time.monotonic()
                    last_ping = time.monotonic()
                    while True:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                        except asyncio.TimeoutError:
                            raw = None
                        if time.monotonic() - last_ping >= 30.0:
                            await ws.send(json.dumps({"method": "ping"}))
                            last_ping = time.monotonic()
                        if raw is not None:
                            self.handle_ws(json.loads(raw))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("hyperliquid account ws down (%s); reconnect in %.0fs", e, backoff)
            finally:
                self._ws_connected = False
                self._need_adopt = True                      # unhealthy until a fresh read is adopted
            if t_up is not None and time.monotonic() - t_up > 10.0:
                backoff = 1.0      # only a connection that held resets the back-off (see marketdata.HELD_S)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    def handle_ws(self, msg: dict) -> None:
        ch, data = msg.get("channel"), msg.get("data")
        if ch == "userFills" and isinstance(data, dict):
            for f in data.get("fills", []):
                tid = int(f.get("tid", 0))
                if tid in self._tids:
                    continue
                self._tids.add(tid)
                ft = f.get("time")
                if self._adopt_ms is not None and ft is not None and int(ft) <= self._adopt_ms:
                    if not data.get("isSnapshot"):
                        self._apply_fill(f, position=False)  # already inside the adopted position: ledger only
                    continue
                self._apply_fill(f)                          # incl. snapshot fills newer than the last read
            if len(self._tids) > 20000:
                self._tids = set(sorted(self._tids)[-10000:])
        elif ch == "orderUpdates" and isinstance(data, list):
            for u in data:
                o = u.get("order") or {}
                cl = o.get("cloid")
                st = u.get("status")
                if not cl:
                    continue
                cid = int(cl, 16)
                if cid in self.orders and st not in ("open", "triggered"):
                    self.orders.pop(cid, None)

    def _apply_fill(self, f: dict, position: bool = True) -> None:
        s = f.get("coin")
        if s not in self.specs:
            return
        sz, px = float(f["sz"]), float(f["px"])
        is_ask = f.get("side") == "A"
        oid = int(f.get("oid", 0))
        if position:
            self.pos[s] += -sz if is_ask else sz
        self._ws_by_oid[oid] = self._ws_by_oid.get(oid, 0.0) + sz
        self._last_fill_at = self.clock()
        booked = self._booked_resp.get(oid, 0.0)
        if not position and booked > 1e-12:              # booked to the ledger at adoption already (N11)
            take = min(booked, sz)
            self._booked_resp[oid] = booked - take
            sz -= take
            if sz <= 1e-12:
                return
        if len(self._ws_by_oid) > 20000:
            for old in sorted(self._ws_by_oid)[:10000]:
                self._ws_by_oid.pop(old, None)
                self._oid_cid.pop(old, None)
                self._booked_resp.pop(old, None)
        cid = self._oid_cid.get(oid) or (int(f["cloid"], 16) if f.get("cloid") else 0)
        o = self.orders.get(cid)
        if o is not None and o.tif != "ioc":                 # a resting maker hedge: what is left of it
            o.size -= sz
            if o.size <= self.specs[s].step / 2:
                self.orders.pop(cid, None)
        fill = Fill(s, is_ask, px, sz, self.clock(), cid, fee_usd=float(f.get("fee") or 0.0),
                    maker=not bool(f.get("crossed", True)), mid=self.feed.books[s].mid)
        if self.on_fill:
            self.on_fill(fill)

    def _pending_units(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for oid, (s, signed, _, _) in list(self._resp_filled.items()):
            seen = self._ws_by_oid.get(oid, 0.0)
            rest = abs(signed) - seen
            if rest <= 1e-12:
                del self._resp_filled[oid]
                continue
            out[s] = out.get(s, 0.0) + (rest if signed > 0 else -rest)
        return out

    # ------------------------------------------------------------------ Exchange port (reads)
    def live_orders(self, sym: str | None = None) -> list[LiveOrder]:
        return [o for o in self.orders.values() if sym is None or o.symbol == sym]

    def order(self, cid: int) -> LiveOrder | None:
        return self.orders.get(cid)

    def pos_units(self, sym: str) -> float:
        return self.pos.get(sym, 0.0) + self._pending_units().get(sym, 0.0)

    def equity(self) -> float | None:
        """accountValue at the last read, marked to market with the positions OF THAT READ (fills since then
        change equity only by their fee and spread, a few cents; audit L9)."""
        if self._equity_at is None:
            return None
        base, mids, pos = self._equity_at
        move = 0.0
        for s in self.specs:
            m = self.feed.books[s].mid
            if m and mids.get(s):
                move += pos.get(s, 0.0) * (m - mids[s])
        return base + move

    def liq_distance_pct(self, sym: str) -> float | None:
        lp, m = self._liq_px.get(sym), self.feed.books[sym].mid
        if not lp or not m or not self.pos_units(sym):
            return None
        return abs(m - lp) / m * 100.0

    def healthy(self) -> bool:
        stale = self.clock() - self._state_at > float(self.cfg["dn"]["outage"]["account_stale_s"])
        return ((self._ws_connected or self._poster is not None) and not stale and self.fatal is None
                and not self._need_adopt)

    def unsettled(self, sym: str) -> bool:
        """True while a send's outcome is unknown in this market, or a settled fill awaits adoption."""
        if self._force_adopt:
            return True
        return any(self.orders.get(c) is not None and self.orders[c].symbol == sym for c in self._unknown)

    # ------------------------------------------------------------------ Exchange port (writes)
    def _precheck(self, a: Approved) -> str | None:
        op = a.op
        if not isinstance(op, Place):
            return None
        if a.t is not None and self.clock() - a.t > self.max_approval_age_s:
            return "stale-approval"
        h = self.halt_check() if self.halt_check else None
        if h is not None and not ((op.reduce_only or op.tag == "hedge") and h[1]):
            return "halted-before-send"
        return None

    async def submit(self, ops: list[Approved]) -> SubmitReport:
        self.require_approved(ops)
        rep = SubmitReport()
        results: list[OpResult | None] = [None] * len(ops)
        places: list[tuple[int, Place]] = []
        cancels: list[tuple[int, int, str]] = []
        for i, a in enumerate(ops):
            op = a.op
            if isinstance(op, Modify):
                results[i] = OpResult(False, "modify-not-supported")       # the pair never rests orders here
            elif isinstance(op, Cancel):
                if op.cid in self.orders:
                    cancels.append((i, op.cid, op.symbol))
                else:
                    results[i] = OpResult(True, "nothing-to-cancel")
            elif isinstance(op, CancelAll):
                for o in self.live_orders(op.symbol):
                    if o.status not in ("unknown",):
                        cancels.append((-1, o.cid, o.symbol))
                results[i] = OpResult(True, "cancel-all")
            elif isinstance(op, Place):
                why = self._precheck(a)
                if why:
                    results[i] = OpResult(False, why)
                elif op.tif not in TIF or op.symbol not in self.specs:
                    results[i] = OpResult(False, "bad-order")
                else:
                    places.append((i, op))
        async with self._lock:
            if cancels:
                await self._send_cancels(cancels, results, rep)
            if places:
                fresh = []
                for (i, op), a in zip(places, [ops[i] for i, _ in places]):
                    why = self._precheck(a)                  # again, after waiting for the lock
                    if why:
                        results[i] = OpResult(False, why)
                    else:
                        fresh.append((i, op))
                if fresh:
                    await self._send_places(fresh, results, rep)
        rep.results = [r if r is not None else OpResult(False, "not-sent") for r in results]
        return rep

    async def _send_cancels(self, cancels, results, rep) -> None:
        action = {"type": "cancelByCloid",
                  "cancels": [{"asset": self.specs[s].market_id, "cloid": cloid_hex(c)} for _, c, s in cancels]}
        try:
            resp, _ = await asyncio.wait_for(self._exchange(action), self.send_timeout_s)
            rep.requests_used += 1
            ok = resp.get("status") == "ok"
        except HlRest.RateLimited:
            rep.rate_limited, ok = True, False
        except Exception as e:  # noqa: BLE001
            log.warning("hyperliquid cancel send failed: %s", e)
            ok = False
        for i, cid, _ in cancels:
            o = self.orders.get(cid)
            if ok and o is not None:
                o.status = "cancelling"
            if i >= 0:
                results[i] = OpResult(ok, "cancel-sent" if ok else "cancel-failed")

    async def _send_places(self, places, results, rep) -> None:
        wires = []
        now = self.clock()
        for _, op in places:
            sp = self.specs[op.symbol]
            sz = round_sz(op.size, sp.size_dec)
            wires.append(order_wire(sp.market_id, not op.is_ask, op.price, sz, op.reduce_only, TIF[op.tif],
                                    cloid_hex(op.cid)))
            self.orders[op.cid] = LiveOrder(op.cid, op.symbol, op.is_ask, op.price, sz, sz, now, now, "pending",
                                            reduce_only=op.reduce_only, tag=op.tag, tif=op.tif)
        action = {"type": "order", "orders": wires, "grouping": "na"}
        try:
            resp, exp = await asyncio.wait_for(self._exchange(action), self.send_timeout_s)
            rep.requests_used += 1
        except HlRest.RateLimited:
            rep.rate_limited = True
            for i, op in places:
                self.orders.pop(op.cid, None)                 # a rate-limited action did not execute
                results[i] = OpResult(False, "rate-limited")
            return
        except Exception as e:  # noqa: BLE001 - timeout / 5xx / network: the outcome is UNKNOWN
            exp_s = (self._nonce + EXPIRES_MS) / 1000.0
            for i, op in places:
                o = self.orders.get(op.cid)
                if o is not None:
                    o.status = "unknown"
                    self._unknown[op.cid] = exp_s
                results[i] = OpResult(False, f"unknown-outcome:{type(e).__name__}")
            log.error("hyperliquid order send outcome unknown (%s); settles after %.1f s", e, exp_s - self.clock())
            return
        if resp.get("status") != "ok":
            msg = str(resp.get("response") or resp)[:160]
            for i, op in places:
                self.orders.pop(op.cid, None)
                results[i] = OpResult(False, f"rejected:{msg}")
            if "Too many" in msg or "rate" in msg.lower():
                rep.rate_limited = True
            return
        statuses = (((resp.get("response") or {}).get("data") or {}).get("statuses") or [])
        for (i, op), st in zip(places, statuses + [None] * (len(places) - len(statuses))):
            results[i] = self._apply_status(op, st)

    def _apply_status(self, op: Place, st) -> OpResult:
        o = self.orders.get(op.cid)
        if isinstance(st, dict) and "filled" in st:
            f = st["filled"]
            oid, tot = int(f["oid"]), float(f["totalSz"])
            self._oid_cid[oid] = op.cid
            seen = self._ws_by_oid.get(oid, 0.0)
            if tot - seen > 1e-12:
                self._resp_filled[oid] = (op.symbol, -tot if op.is_ask else tot, self.clock(),
                                          float(f.get("avgPx") or op.price))
            self.orders.pop(op.cid, None)                     # an IOC is done once answered
            return OpResult(True, f"filled {tot} @ {f.get('avgPx')}")
        if isinstance(st, dict) and "resting" in st:
            oid = int(st["resting"]["oid"])
            self._oid_cid[oid] = op.cid
            if o is not None:
                o.status, o.exch_id = "open", oid
            return OpResult(True, "resting")
        err = str(st.get("error") if isinstance(st, dict) else st)
        self.orders.pop(op.cid, None)
        if "could not immediately match" in err:
            return OpResult(True, "ioc-no-fill")              # an IOC that found nothing inside its limit
        return OpResult(False, f"error:{err[:120]}")
