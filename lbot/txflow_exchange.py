"""TxFlowExchange: the real TxFlow order venue (testnet and live use this same class).

Same port and the same safety properties as LighterExchange (tests/test_txflow_exchange.py):
  * submit() takes only Approved ops, so every order has been through RiskManager.approve(); internal
    cancels (orphans at startup and in reconcile) go through the same approver;
  * a real-money env is refused unless mode is live AND live_ok (set only on the gated live path) AND
    `txflow.bot_permission_confirmed` with a `permission_reference` (TxFlow Terms 3.1(l): bots need written
    permission). That is the third check; config.check_live_gate is the first;
  * a create/modify whose approval is older than 2 s, or that meets a halt that started after it was
    approved, is dropped right before signing (cancels always go);
  * the agent key never leaves txflow_signer.AgentSigner and is registered with the log filter.

TxFlow facts this relies on (docs.txflow.com, read 25 Oct 2026):
  * one /exchange status per action, and "success" means accepted by CONSENSUS, not executed: whether an
    order rested, filled, or was rejected (a post-only that would cross) comes only from orderUpdates or
    frontendOpenOrders. So a place stays `pending` until orderUpdates names its oid;
  * nonces are millisecond timestamps, unique per signer: we send strictly increasing ones;
  * there is no native cancel-all and no order expiry on perps (no dead-man switch): CancelAll is one
    cancelByCloid action listing every order, and an order rests until cancelled. A bot that dies leaves
    its quotes up until the supervisor restarts it (startup cancels orphans) or a human cancels them;
  * modify2 needs the venue's oid and keeps queue priority; a rate-limited (429) action did not execute;
    a timeout or 5xx is an unknown outcome, resolved by reading, never by guessing;
  * fills come from the account's own trades (users = [taker, maker], tid), gaps are refilled from
    userFills by tid; positions and equity from clearinghouseState (WS push + REST every reconcile_s).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from typing import Callable

import websockets

from .config import SecretFilter, TxFlowCreds
from .envs import Env
from .exchange import Exchange, OpResult, SubmitReport
from .markets import MarketSpec
from .orders import Approved, Cancel, CancelAll, Fill, LiveOrder, Modify, Place
from .positions import PositionBook
from .ratelimit import SlidingWindow
from .txflow_marketdata import TxRest
from .txflow_signer import (AgentSigner, SignError, cancel_action, cancel_by_cloid_action, fmt_decimal,
                            modify_action, order_action, order_body, update_leverage_action)

log = logging.getLogger("lbot.txflow")

DEAD = {"Filled", "Canceled", "PartialCanceled", "Rejected"}
OPEN = {"Open", "PartialFilled"}
# rejections that no retry can fix: halt quoting (reduce-only exits stay possible) and tell the human
FATAL_TEXT = ("is not authorized by any account", "not in whitelist", "please deposit first",
              "no trading account", "blacklisted", "exchange is not allowed", "not authorized for this channel")
CLOID_PREFIX = "lb"


def _f(x, default=0.0) -> float:
    try:
        v = float(x)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def cloid_of(cid: int) -> str:
    return f"{CLOID_PREFIX}{cid}"


def cid_of(cloid) -> int | None:
    if isinstance(cloid, str) and cloid.startswith(CLOID_PREFIX) and cloid[len(CLOID_PREFIX):].isdigit():
        return int(cloid[len(CLOID_PREFIX):])
    return None


class TxFlowExchange(Exchange):
    name = "txflow"

    def __init__(self, *, env: Env, creds: TxFlowCreds, specs: dict[str, MarketSpec], feed, cfg: dict, mode: str,
                 rest: TxRest | None = None, signer: AgentSigner | None = None,
                 clock: Callable[[], float] = time.time, live_ok: bool = False):
        if env.venue != "txflow":
            raise ValueError(f"{env.name} is not a TxFlow env")
        if mode not in ("testnet", "live"):
            raise ValueError("TxFlowExchange is only for testnet/live runs")
        if env.real_money and not (mode == "live" and live_ok is True):
            raise ValueError(f"{env.name} is a real-money exchange: refused outside the gated live path")
        if mode == "live" and not env.real_money:
            raise ValueError(f"mode live on test exchange {env.name}")
        if mode == "live":
            tx = cfg.get("txflow") or {}
            if tx.get("bot_permission_confirmed") is not True or not str(tx.get("permission_reference", "")).strip():
                raise ValueError("TxFlow live trading needs TxFlow's written bot permission "
                                 "(txflow.bot_permission_confirmed + txflow.permission_reference)")
        if creds.env != env.name:
            raise ValueError(f"credentials are for {creds.env!r}, not {env.name!r}")
        self.env, self.creds, self.specs, self.feed, self.cfg, self.mode = env, creds, specs, feed, cfg, mode
        self.rest, self.signer, self.clock = rest, signer, clock
        self._own_rest = rest is None
        self.by_id = {sp.market_id: s for s, sp in specs.items()}
        self.maker_fee_bps, self.taker_fee_bps = env.maker_fee_bps, env.taker_fee_bps
        self.orders: dict[int, LiveOrder] = {}
        self.by_oid: dict[int, int] = {}              # venue oid -> our cid
        self.book = PositionBook()                    # our own fill accounting (cross-check only)
        self.positions: dict[str, float] = {s: 0.0 for s in specs}
        self.liq_price: dict[str, float] = {}
        self.leverage: dict[str, int] = {}
        self.rest_equity: float | None = None
        self._rest_mark: dict[str, float] = {}
        self._rest_pos: dict[str, float] = {}
        self._rest_at = 0.0
        self._mismatch: dict[str, int] = {}
        self._fills_since_poll: list[tuple[str, float, float]] = []
        self.fatal: str | None = None
        self.approver: Callable | None = None         # risk.approve: internal cancels go through it too
        self.halt_check: Callable[[], tuple | None] | None = None
        self.max_approval_age_s = 2.0
        self.send_timeout_s = 10.0
        self.info_lim = SlidingWindow(600)             # /info allows 50/s per IP; we stay far below
        self._lock = asyncio.Lock()
        self._last_nonce = 0
        self._seen_tids: set[int] = set()
        self._t0_ms = int(clock() * 1000)              # trades before this run are history
        self._gap_since: float | None = None           # account WS was down from here: refill fills
        self._ws_connected = False
        self._ws_up = asyncio.Event()
        self._ws_task: asyncio.Task | None = None
        self._poll_task: asyncio.Task | None = None
        self._stop = False
        self.errors = 0
        self.agent_address: str | None = None

    # ------------------------------------------------------------------ lifecycle
    async def start(self, background: bool = True) -> None:
        """Check the agent and the account, read state, cancel orphans, set leverage, then
        (background=True) start the account WebSocket and the reconcile loop."""
        if self.rest is None:
            self.rest = TxRest(self.env.rest)
            await self.rest.__aenter__()
        SecretFilter.register(self.creds.private_key())
        if self.signer is None:
            self.signer = AgentSigner(self.creds.private_key(), self.env.eip712_name, self.env.chain_id)
        self.agent_address = self.signer.address
        own = await self._info({"type": "agentOwner", "agent": self.signer.address})
        owner = str((own or {}).get("user") or "").lower()
        if not owner:
            raise SignError(f"agent {self.signer.address} is not approved on {self.env.name}: approve it from "
                            "your wallet first (docs/txflow-setup.md)")
        if owner != self.creds.account:
            raise SignError(f"agent {self.signer.address} trades for {owner[:6]}...{owner[-4:]}, not for "
                            "TXFLOW_ACCOUNT_ADDRESS: wrong agent key or wrong account in .env")
        await self._check_eligible()
        st = await self._info({"type": "clearinghouseState", "user": self.creds.account, "accountType": "perp"})
        self._ingest_state(st or {}, first=True)
        log.info("txflow account %s...%s on %s ok (agent %s...%s), equity %s", self.creds.account[:6],
                 self.creds.account[-4:], self.env.name, self.signer.address[:6], self.signer.address[-4:],
                 self.rest_equity)
        await self._clear_orphans()
        await self._ensure_leverage()
        if not background:
            self._ws_connected = True
            self._ws_up.set()
            return
        self._ws_task = asyncio.create_task(self._ws_loop(), name="txflow-account-ws")
        self._poll_task = asyncio.create_task(self._poll_loop(), name="txflow-account-poll")
        try:
            await asyncio.wait_for(self._ws_up.wait(), 20.0)
        except asyncio.TimeoutError:
            raise SignError("TxFlow account WebSocket did not connect within 20 s") from None

    async def stop(self) -> None:
        self._stop = True
        for t in (self._ws_task, self._poll_task):
            if t:
                t.cancel()
        await asyncio.gather(*(t for t in (self._ws_task, self._poll_task) if t), return_exceptions=True)
        if self._own_rest and self.rest is not None:
            await self.rest.close()

    async def _check_eligible(self) -> None:
        """accountStatus is a pre-check, not the authority (/exchange is): a refusal stops us with a
        clear reason (mainnet whitelist, access code, no deposit); an unreachable check only warns."""
        try:
            d = await asyncio.wait_for(self.rest.post("/account-status", {"type": "accountStatus",
                                                                          "user": self.creds.account}), 15.0)
        except Exception as e:  # noqa: BLE001
            log.warning("txflow accountStatus pre-check unavailable (%r); /exchange will decide", e)
            return
        data = (d or {}).get("data") or {}
        if (d or {}).get("success") and data.get("eligible") is False:
            raise SignError(f"TxFlow says this account cannot trade on {self.env.name}: "
                            f"{data.get('reason') or 'not eligible'}")

    # ------------------------------------------------------------------ Exchange port
    def live_orders(self, sym: str | None = None) -> list[LiveOrder]:
        return [o for o in self.orders.values() if sym is None or o.symbol == sym]

    def order(self, cid: int) -> LiveOrder | None:
        return self.orders.get(cid)

    def pos_units(self, sym: str) -> float:
        return self.positions.get(sym, 0.0)

    def equity(self) -> float | None:
        if self.rest_equity is None:
            return None
        adj = 0.0
        for s, p0 in self._rest_pos.items():
            m0, m1 = self._rest_mark.get(s), self.feed.books[s].mid if s in self.feed.books else None
            if m0 and m1 and p0:
                adj += p0 * (m1 - m0)
        for s, q, px in self._fills_since_poll:          # a fill since the read: cash moved at px, mark at mid
            m1 = self.feed.books[s].mid if s in self.feed.books else None
            if m1:
                adj += q * (m1 - px)
        return self.rest_equity + adj

    def liq_distance_pct(self, sym: str) -> float | None:
        lp, m = self.liq_price.get(sym), self.feed.books[sym].mid
        if not lp or lp <= 0 or not m or abs(self.pos_units(sym)) < 1e-12:
            return None
        return abs(m - lp) / m * 100.0

    def healthy(self) -> bool:
        return self._ws_connected and self.clock() - self._rest_at < 120 and self.fatal is None

    # ------------------------------------------------------------------ requests
    def _next_nonce(self) -> int:
        n = max(int(self.clock() * 1000), self._last_nonce + 1)
        self._last_nonce = n
        return n

    async def _info(self, body: dict):
        if not await self.info_lim.acquire(1, max_wait=10.0):
            raise TxRest.Error("no /info budget")
        return await asyncio.wait_for(self.rest.info(body), 15.0)

    async def _post_action(self, action: dict, *, confirm: bool = False) -> tuple[str, str, int | None]:
        """Sign and send one action. Returns (kind, detail, code); kind is ok | rejected | rate | nonce |
        unknown. Only `ok` and `unknown` may have executed."""
        body = self.signer.envelope(action, self._next_nonce())
        body["signatureChainId"] = None
        if confirm:
            body["confirm"] = "executed"
        try:
            status, d = await asyncio.wait_for(self.rest.post("/exchange", body, raw=True), self.send_timeout_s)
        except TxRest.RateLimited:
            return "rate", "429", 429
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - timeout, reset, bad body: the action may have gone through
            return "unknown", f"{type(e).__name__}", None
        if not isinstance(d, dict) or status >= 500 or status == 202 or d.get("status") == "pending":
            return "unknown", f"http {status}", None
        if d.get("status") == "ok":
            sts = ((d.get("data") or {}).get("data") or {}).get("statuses") or ["success"]
            s0 = sts[0]
            if isinstance(s0, dict) and "error" in s0:            # only with confirm=executed
                return "rejected", str(s0["error"])[:160], d.get("code")
            return "ok", "accepted", 0
        msg = str(d.get("message") or d.get("response") or "")
        code = d.get("code")
        low = msg.lower()
        if "rate limit" in low:
            return "rate", msg[:120], code
        if "nonce" in low:
            return "nonce", msg[:120], code
        if any(t in low for t in FATAL_TEXT):
            self.fatal = f"TxFlow refused the agent/account: {msg[:100]}"
            log.error("FATAL: %s", self.fatal)
        return "rejected", msg[:160], code

    # ------------------------------------------------------------------ submit
    def stuck_cancels(self, now: float, after_s: float = 4.0) -> list[Approved]:
        """Per-order cancels for orders still alive after a cancel; 4 s, then doubling up to 60 s per order."""
        out: list[Approved] = []
        for o in self.orders.values():
            if o.status != "cancelling" or o.cancel_at is None:
                continue
            tries = getattr(o, "_cancel_tries", 0)
            wait = after_s if o.cancel_at == 0.0 else min(60.0, after_s * (2 ** tries))
            if now - o.cancel_at > wait:
                o.cancel_at = now
                o._cancel_tries = tries + 1                     # type: ignore[attr-defined]
                out.append(self._approve(Cancel(o.symbol, o.cid)))
        return out

    def _approve(self, op):
        if self.approver is None:
            raise RuntimeError("TxFlowExchange.approver (risk.approve) is not wired")
        return self.approver(op)

    async def submit(self, ops: list[Approved]) -> SubmitReport:
        """Consecutive ops of one kind share one action (orders: one `order`, cancels: one cancelByCloid);
        every modify is its own modify2. Actions go out in the order given."""
        self.require_approved(ops)
        rep = SubmitReport(requests_used=0)
        results: dict[int, OpResult] = {}
        groups: list[tuple[str, list[tuple[int, Approved]]]] = []
        for i, a in enumerate(ops):
            op = a.op
            if isinstance(op, CancelAll):
                if not any(op.symbol is None or o.symbol == op.symbol for o in self.orders.values()):
                    results[i] = OpResult(True, "nothing-to-cancel")
                    continue
                kind = "cancel"
            elif isinstance(op, (Modify, Cancel)) and op.cid not in self.orders:
                results[i] = OpResult(False, "unknown-order")           # already gone: harmless
                continue
            elif isinstance(op, Modify):
                if self.orders[op.cid].exch_id is None:
                    results[i] = OpResult(False, "no-order-id-yet")      # orderUpdates has not named it
                    continue
                kind = "modify"
            elif isinstance(op, Cancel):
                kind = "cancel"
            elif isinstance(op, Place):
                kind = "place"
            else:
                raise TypeError(f"unexpected op {op!r}")
            if kind != "modify" and groups and groups[-1][0] == kind and len(groups[-1][1]) < 50:
                groups[-1][1].append((i, a))
            else:
                groups.append((kind, [(i, a)]))
        for g, (kind, items) in enumerate(groups):
            res = await self._send_group(kind, [a for _, a in items], rep)
            for (i, _), r in zip(items, res):
                results[i] = r
            if rep.rate_limited or self.fatal:
                for _, later in groups[g + 1:]:
                    for i, _ in later:
                        results[i] = OpResult(False, "skipped-after-error")
                break
        rep.results = [results[i] for i in range(len(ops))]
        return rep

    def _precheck(self, a: Approved) -> str | None:
        op = a.op
        if not isinstance(op, (Place, Modify)):
            return None
        if a.t is not None and self.clock() - a.t > self.max_approval_age_s:
            return "stale-approval"
        h = self.halt_check() if self.halt_check else None
        if h is not None and not (isinstance(op, Place) and op.reduce_only and h[1]):
            return "halted-before-send"
        return None

    async def _send_group(self, kind: str, chunk: list[Approved], rep: SubmitReport, *,
                          confirm: bool = False) -> list[OpResult]:
        async with self._lock:
            results: list[OpResult | None] = [None] * len(chunk)
            for i, a in enumerate(chunk):
                why = self._precheck(a)
                if why:
                    results[i] = OpResult(False, why)
            send = [a for a, r in zip(chunk, results) if r is None]
            if not send:
                return results                                         # type: ignore[return-value]
            res = await self._send_locked(kind, send, rep, confirm)
            it = iter(res)
            return [r if r is not None else next(it) for r in results]

    def _build(self, kind: str, chunk: list[Approved]) -> list[tuple[dict, list[int]]]:
        """[(action, indices of the ops it carries)]. A cancel group can need two actions: cancelByCloid for
        our orders and cancel-by-oid for orphans that carry no cloid of ours."""
        if kind == "place":
            bodies = []
            for a in chunk:
                op = a.op
                sp = self.specs[op.symbol]
                bodies.append(order_body(sp.market_id, not op.is_ask, fmt_decimal(op.price, sp.price_dec),
                                         fmt_decimal(op.size, sp.size_dec), op.reduce_only,
                                         "Alo" if op.tif == "post_only" else "Ioc", cloid_of(op.cid)))
            return [(order_action(bodies), list(range(len(chunk))))]
        if kind == "modify":
            # modify2 takes the new TOTAL size and keeps what already filled; Modify.size is the size we
            # want resting, so total = filled so far + wanted remainder
            op = chunk[0].op
            lo = self.orders[op.cid]
            sp = self.specs[lo.symbol]
            filled = max(0.0, lo.orig_size - lo.size)
            return [(modify_action(lo.exch_id, fmt_decimal(op.price, sp.price_dec),
                                   fmt_decimal(filled + op.size, sp.size_dec)), [0])]
        by_cloid: dict[tuple[int, str], set[int]] = {}
        by_oid: dict[tuple[int, int], set[int]] = {}
        for i, a in enumerate(chunk):
            op = a.op
            targets = ([o for o in self.orders.values() if op.symbol is None or o.symbol == op.symbol]
                       if isinstance(op, CancelAll) else [self.orders[op.cid]] if op.cid in self.orders else [])
            for o in targets:
                asset = self.specs[o.symbol].market_id
                if o.cid > 0:
                    by_cloid.setdefault((asset, cloid_of(o.cid)), set()).add(i)
                elif o.exch_id is not None:
                    by_oid.setdefault((asset, o.exch_id), set()).add(i)
        out = []
        if by_cloid:
            out.append((cancel_by_cloid_action(list(by_cloid)), sorted(set().union(*by_cloid.values()))))
        if by_oid:
            out.append((cancel_action(list(by_oid)), sorted(set().union(*by_oid.values()))))
        return out

    async def _send_locked(self, kind: str, chunk: list[Approved], rep: SubmitReport,
                           confirm: bool) -> list[OpResult]:
        try:
            actions = self._build(kind, chunk)
        except Exception as e:  # noqa: BLE001 - a bad price/size or missing oid: nothing was sent
            self.errors += 1
            return [OpResult(False, f"build-error:{type(e).__name__}") for _ in chunk]
        if not actions:
            return [OpResult(True, "nothing-to-cancel") for _ in chunk]
        self._mark_pending(chunk)
        out: list[OpResult | None] = [None] * len(chunk)
        for action, idx in actions:
            for attempt in (1, 2):
                rep.requests_used += 1
                try:
                    res, detail, code = await self._post_action(action, confirm=confirm)
                except SignError as e:
                    res, detail, code = "rejected", f"sign-error:{e}"[:120], None
                if res == "nonce" and attempt == 1:
                    log.warning("txflow nonce rejected (%s): re-signing once with a fresh nonce", detail)
                    continue
                break
            part = [chunk[i] for i in idx]
            if res == "ok":
                r = OpResult(True, "accepted")
            elif res == "unknown":
                self._keep_alt(part)
                self.errors += 1
                log.warning("txflow %s outcome unknown (%s): reconcile will settle it", kind, detail)
                r = OpResult(True, "unknown-outcome")
            elif res == "rate":
                rep.rate_limited = True
                self._unmark(part)
                r = OpResult(False, "rate-limited", code)
            else:
                self._unmark(part)
                self.errors += 1
                r = OpResult(False, f"rejected:{code}:{detail}"[:160], code)
            for i in idx:
                if out[i] is None or out[i].ok:                 # a failure in any action wins
                    out[i] = r
            if rep.rate_limited:
                break
        return [r if r is not None else OpResult(False, "skipped-after-error") for r in out]

    def _keep_alt(self, chunk: list[Approved]) -> None:
        """After an unconfirmed modify the venue holds either the old or the new price: the risk gate
        counts both (LiveOrder.alt) until orderUpdates or reconcile settles it."""
        for a in chunk:
            if isinstance(a.op, Modify):
                o = self.orders.get(a.op.cid)
                if o is not None and hasattr(o, "_prev"):
                    o.alt = o._prev                                   # type: ignore[attr-defined]

    def _mark_pending(self, chunk: list[Approved]) -> None:
        now = self.clock()
        for a in chunk:
            op = a.op
            if isinstance(op, Place):
                self.orders[op.cid] = LiveOrder(
                    cid=op.cid, symbol=op.symbol, is_ask=op.is_ask, price=op.price, size=op.size,
                    orig_size=op.size, created=now, modified=now, status="pending",
                    reduce_only=op.reduce_only, tag=op.tag, tif=op.tif)
            elif isinstance(op, Modify):
                o = self.orders.get(op.cid)
                if o:
                    filled = max(0.0, o.orig_size - o.size)
                    o._prev = (o.price, o.size)                       # type: ignore[attr-defined]
                    o._prev_orig = o.orig_size                        # type: ignore[attr-defined]
                    o.price, o.size, o.modified = op.price, op.size, now
                    o.orig_size = filled + op.size
            elif isinstance(op, (Cancel, CancelAll)):
                for o in self.orders.values():
                    if (isinstance(op, Cancel) and o.cid == op.cid) or \
                            (isinstance(op, CancelAll) and (op.symbol is None or o.symbol == op.symbol)):
                        if o.status != "cancelling":
                            o._prev_status = o.status                 # type: ignore[attr-defined]
                            o.status = "cancelling"
                        o.cancel_at = now

    def _unmark(self, chunk: list[Approved]) -> None:
        """The venue refused the action: nothing executed, restore local state."""
        for a in chunk:
            op = a.op
            if isinstance(op, Place):
                self.orders.pop(op.cid, None)
            elif isinstance(op, Modify):
                o = self.orders.get(op.cid)
                if o and hasattr(o, "_prev"):
                    o.price, o.size = o._prev                          # type: ignore[attr-defined]
                    o.orig_size = getattr(o, "_prev_orig", o.orig_size)
            elif isinstance(op, Cancel):
                # never back to `open`: stuck_cancels() re-sends in 4 s, or reconcile drops a gone order
                o = self.orders.get(op.cid)
                if o and o.status == "cancelling":
                    o.cancel_at = self.clock()
            elif isinstance(op, CancelAll):
                for o in self.orders.values():                        # per-order cancels on the next tick
                    if o.status == "cancelling" and (op.symbol is None or o.symbol == op.symbol):
                        o.cancel_at = 0.0

    # ------------------------------------------------------------------ account state
    def _ingest_state(self, st: dict, first: bool = False) -> None:
        """clearinghouseState (REST or WS push): equity, positions, liquidation prices, leverage."""
        ms = st.get("marginSummary") or {}
        eq = ms.get("accountValue")
        if eq not in (None, ""):
            self.rest_equity = _f(eq, self.rest_equity)
        self._rest_at = self.clock()
        self._rest_pos, self._rest_mark = {}, {}
        self._fills_since_poll = []
        seen = set()
        for ap in st.get("assetPositions") or []:
            p = ap.get("position") or {}
            try:
                sym = self.by_id.get(int(p.get("asset")))
            except (TypeError, ValueError):
                sym = None
            if sym is None:
                continue
            seen.add(sym)
            units = _f(p.get("szi"))
            self._rest_pos[sym] = units
            m = self.feed.books[sym].mid
            if m:
                self._rest_mark[sym] = m
            lp = _f(p.get("liquidationPx"))
            if lp > 0:
                self.liq_price[sym] = lp
            else:
                self.liq_price.pop(sym, None)
            lev = (p.get("leverage") or {}).get("value")
            if lev:
                self.leverage[sym] = int(lev)
            self._adopt_position(sym, units, first)
        for s in self.specs:
            if s not in seen:
                self.liq_price.pop(s, None)
                self._adopt_position(s, 0.0, first)          # closed positions are not listed

    def _adopt_position(self, sym: str, units: float, first: bool) -> None:
        """Our fills are applied as they stream in, so one disagreement can be a read that predates a fill;
        a second one in a row means our view is wrong and the venue wins."""
        if abs(self.positions.get(sym, 0.0) - units) > self.specs[sym].step * 0.5:
            self._mismatch[sym] = self._mismatch.get(sym, 0) + 1
            if not first:
                log.warning("position mismatch %s: ours %.6f vs venue %.6f (%d)", sym,
                            self.positions.get(sym, 0.0), units, self._mismatch[sym])
            if self._mismatch[sym] >= 2 or first:
                self.positions[sym] = units
                self._mismatch[sym] = 0
        else:
            self._mismatch[sym] = 0

    async def _open_orders(self) -> list[dict]:
        d = await self._info({"type": "frontendOpenOrders", "user": self.creds.account, "limit": 200})
        return [o for o in (d or []) if isinstance(o, dict)]

    def _register_venue_order(self, row: dict) -> int | None:
        """Track an order we did not place in this run (a previous run's, or one placed by hand) so it can be
        cancelled through the gate: our own cloid keeps its cid, anything else gets cid = -oid."""
        try:
            sym = self.by_id.get(int(row.get("asset", -1)))
            oid = int(row.get("oid", 0) or 0)
        except (TypeError, ValueError):
            return None
        if sym is None or not oid:
            return None                      # other markets are not ours to touch
        cid = cid_of(row.get("cloid")) or -oid
        now = self.clock()
        self.orders[cid] = LiveOrder(cid=cid, symbol=sym, is_ask=(row.get("side") == "A"),
                                     price=_f(row.get("limitPx")), size=_f(row.get("sz")),
                                     orig_size=_f(row.get("origSz")), created=now, modified=now, status="open",
                                     exch_id=oid, reduce_only=bool(row.get("reduceOnly")))
        self.by_oid[oid] = cid
        return cid

    async def _clear_orphans(self) -> None:
        """Start with a clean slate: cancel anything resting on our markets from a previous run (or by
        hand), and wait for execution so the leverage update that follows is not refused."""
        rows = await self._open_orders()
        cids = [c for c in (self._register_venue_order(r) for r in rows) if c is not None]
        if not cids:
            return
        log.warning("cancelling %d orphan order(s) on %s left by a previous run or placed by hand",
                    len(cids), sorted({self.orders[c].symbol for c in cids}))
        ops = [self._approve(Cancel(self.orders[c].symbol, c)) for c in cids]
        res = await self._send_group("cancel", ops, SubmitReport(), confirm=True)
        for c, r in zip(cids, res):
            if r.ok and r.detail == "accepted":       # confirm=executed: the cancel has run, not just queued
                self._drop(c)

    async def _ensure_leverage(self) -> None:
        """Venue leverage = floor(risk.leverage_cap), cross margin: the exchange enforces the same ceiling
        as our gate. A refusal (open orders, a position above the tier) is logged, not fatal."""
        want = max(1, int(math.floor(float(self.cfg["risk"]["leverage_cap"]))))
        if self.halt_check and self.halt_check():
            log.warning("leverage not set: the bot is halted (%s)", self.halt_check()[0])
            return
        for sym, sp in self.specs.items():
            if self.leverage.get(sym) == want:
                continue
            async with self._lock:
                res, detail, _ = await self._post_action(update_leverage_action(sp.market_id, want, "cross"),
                                                         confirm=True)
            if res == "ok":
                self.leverage[sym] = want
                log.info("txflow leverage %s set to %dx cross", sym, want)
            else:
                log.warning("txflow leverage %s not set (%s: %s)", sym, res, detail)

    async def _poll_loop(self) -> None:
        every = float(self.cfg["limits"]["reconcile_s"])
        last = self.clock()
        while not self._stop:
            await asyncio.sleep(1.0)
            if self.clock() - last < every and not (self._gap_since is not None and self._ws_connected):
                continue
            last = self.clock()
            try:
                await self.reconcile()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("txflow reconcile failed: %r", e)

    async def reconcile(self) -> None:
        """REST cross-check: equity and positions, ghost/orphan orders, and fills missed while the account
        WebSocket was down."""
        st = await self._info({"type": "clearinghouseState", "user": self.creds.account, "accountType": "perp"})
        if st:
            self._ingest_state(st)
        rows = await self._open_orders()
        now = self.clock()
        seen: set[int] = set()
        orphans: list[int] = []
        for row in rows:
            try:
                oid = int(row.get("oid", 0) or 0)
                sym = self.by_id.get(int(row.get("asset", -1)))
            except (TypeError, ValueError):
                continue
            if sym is None or not oid:
                continue
            cid = cid_of(row.get("cloid")) or self.by_oid.get(oid)
            lo = self.orders.get(cid) if cid is not None else None
            if lo is None:
                c = self._register_venue_order(row)
                if c is not None:
                    orphans.append(c)
                continue
            seen.add(cid)
            lo.exch_id = oid
            self.by_oid[oid] = cid
            if lo.status in ("open", "pending") and now - lo.modified > 5:
                lo.price = _f(row.get("limitPx"), lo.price)
                lo.size = _f(row.get("sz"), lo.size)
                lo.orig_size = _f(row.get("origSz"), lo.orig_size)
                lo.alt = None
                lo.status = "open"
        for cid, lo in list(self.orders.items()):
            if cid in seen or cid in orphans:
                continue
            if lo.status != "pending" and now - lo.modified > 15:
                log.warning("order %s (%s) not on TxFlow any more: dropping it locally", cid, lo.symbol)
                self._drop(cid)
            elif lo.status == "pending" and now - lo.created > 30:
                self._drop(cid)
        if orphans:
            log.warning("orphan order(s) %s on TxFlow: cancelling", orphans)
            ops = [self._approve(Cancel(self.orders[c].symbol, c)) for c in orphans]
            await self._send_group("cancel", ops, SubmitReport())
        if self._gap_since is not None and self._ws_connected:
            since = self._gap_since
            await self._refill_fills(since)
            if self._gap_since == since:
                self._gap_since = None

    async def _refill_fills(self, since: float) -> None:
        start = max(self._t0_ms, int((since - 10.0) * 1000))
        d = await self._info({"type": "userFills", "user": self.creds.account, "accountType": ["perp"],
                              "startTimeMs": start, "limit": 2000})
        rows = (d or {}).get("data") if isinstance(d, dict) else d
        n = 0
        for r in sorted(rows or [], key=lambda r: int(r.get("time", 0) or 0)):
            n += self._ingest_fill_row(r)
        if n:
            log.warning("recovered %d fill(s) missed while the account WebSocket was down", n)

    def _drop(self, cid: int) -> None:
        lo = self.orders.pop(cid, None)
        if lo is not None and lo.exch_id is not None:
            self.by_oid.pop(lo.exch_id, None)

    # ------------------------------------------------------------------ account websocket
    def handle_account_msg(self, msg: dict) -> None:
        ch, data = msg.get("channel"), msg.get("data")
        if ch == "orderUpdates":
            for u in data if isinstance(data, list) else [data]:
                if isinstance(u, dict):
                    self._ingest_order_update(u)
        elif ch == "clearinghouseState" and isinstance(data, dict):
            if str(data.get("user") or self.creds.account).lower() == self.creds.account:
                self._ingest_state(data)
        elif ch == "trades":
            for t in data if isinstance(data, list) else [data]:
                if isinstance(t, dict):
                    self._ingest_ws_trade(t)

    def _ingest_order_update(self, u: dict) -> None:
        o = u.get("order") or {}
        st = u.get("status", "")
        try:
            oid = int(o.get("oid", 0) or 0)
        except (TypeError, ValueError):
            return
        cid = cid_of(o.get("cloid"))
        if cid is None:
            cid = self.by_oid.get(oid)
        lo = self.orders.get(cid) if cid is not None else None
        if lo is None:
            return                              # not ours, or already gone: reconcile handles orphans
        if st in DEAD:
            if st == "Rejected":
                log.info("txflow order %s (%s) rejected by the matcher", cid, lo.symbol)
            self._drop(cid)
            return
        if oid:
            lo.exch_id = oid
            self.by_oid[oid] = cid
        if lo.status != "cancelling":
            lo.status = "open" if st in OPEN else "pending"
        lo.size = _f(o.get("sz"), lo.size)
        lo.orig_size = _f(o.get("origSz"), lo.orig_size)
        lo.price = _f(o.get("limitPx"), lo.price)
        lo.alt = None                                  # the venue told us where the order is

    def _ingest_ws_trade(self, t: dict) -> None:
        users = [str(x).lower() for x in (t.get("users") or [])] + ["", ""]
        taker, maker = users[0], users[1]
        me = self.creds.account
        if me not in (taker, maker):
            return
        if taker == maker:
            log.error("self-trade reported on TxFlow (tid %s): the venue's STP should prevent this", t.get("tid"))
        is_maker = maker == me
        taker_buy = t.get("side") == "B"
        sold = taker_buy if is_maker else not taker_buy
        fee = t.get("makerFee" if is_maker else "takerFee")
        self._fill(t.get("tid"), t.get("instrumentId", t.get("coin")), sold, t.get("px"), t.get("sz"),
                   t.get("time"), fee, is_maker)

    def _ingest_fill_row(self, r: dict) -> int:
        maker = r.get("tradeSide") == "Maker" if r.get("tradeSide") else None
        return self._fill(r.get("tid"), r.get("instrumentId", r.get("coin")), r.get("side") == "A", r.get("px"),
                          r.get("sz"), r.get("time"), r.get("fee"), maker)

    def _fill(self, tid, asset, sold: bool, px, sz, ts_ms, fee, maker: bool | None) -> int:
        try:
            tid = int(tid)
            sym = self.by_id.get(int(asset))
        except (TypeError, ValueError):
            return 0
        if sym is None or tid in self._seen_tids:
            return 0
        self._seen_tids.add(tid)
        if len(self._seen_tids) > 20000:
            self._seen_tids = set(sorted(self._seen_tids)[10000:])
        if int(ts_ms or 0) < self._t0_ms:
            return 0                                      # history from before this run
        price, size = _f(px), _f(sz)
        if price <= 0 or size <= 0:
            return 0
        if maker is None:
            maker = True
        fee_usd = _f(fee, None) if fee not in (None, "") else None
        if fee_usd is None:
            fee_usd = price * size * (self.maker_fee_bps if maker else self.taker_fee_bps) / 1e4
        f = Fill(sym, sold, price, size, self.clock(), 0, fee_usd=fee_usd, maker=maker,
                 mid=self.feed.books[sym].mid)
        self.book.apply(f)
        self.positions[sym] = self.positions.get(sym, 0.0) + (-size if sold else size)
        self._fills_since_poll.append((sym, -size if sold else size, price))
        if self.on_fill:
            self.on_fill(f)
        return 1

    def subscriptions(self) -> list[dict]:
        a = self.creds.account
        subs = [{"type": "orderUpdates", "user": a}, {"type": "clearinghouseState", "user": a}]
        subs += [{"type": "trades", "coin": str(sp.market_id), "user": a} for sp in self.specs.values()]
        return subs

    async def _ws_loop(self) -> None:
        backoff = 1.0
        while not self._stop:
            try:
                async with websockets.connect(self.env.ws, max_size=None, ping_interval=None) as ws:
                    for sub in self.subscriptions():
                        await ws.send(json.dumps({"method": "subscribe", "type": sub["type"], "subscription": sub}))
                    self._ws_connected = True
                    self._ws_up.set()
                    backoff = 1.0
                    last_ping = last_rx = time.monotonic()
                    while not self._stop:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
                        except asyncio.TimeoutError:
                            raw = None
                        if time.monotonic() - last_ping >= 9.0:          # silent clients are closed at ~16 s
                            await ws.send(json.dumps({"method": "ping"}))
                            last_ping = time.monotonic()
                        if raw is None:
                            if time.monotonic() - last_rx > 30.0:        # not even a pong: the socket is dead
                                raise ConnectionError("account ws silent for 30 s, pong included")
                            continue
                        last_rx = time.monotonic()
                        msg = json.loads(raw)
                        if msg.get("method") == "PONG" or msg.get("channel") == "pong":
                            continue
                        if msg.get("type") == "error":
                            log.warning("txflow account ws error frame: %s", str(msg)[:200])
                            continue
                        self.handle_account_msg(msg)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("txflow account ws down (%r); reconnect in %.0fs", e, backoff)
            finally:
                if self._ws_connected and self._gap_since is None:
                    self._gap_since = self.clock()       # fills while down are refilled from userFills
                self._ws_connected = False
            if self._stop:
                break
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)
