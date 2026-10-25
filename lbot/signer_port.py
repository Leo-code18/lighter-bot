"""The only module that touches the lighter-sdk signer (a native Go library that holds the API
private key). Everything else talks to the SignerPort interface, so tests run with a fake and the
key never travels further than SdkSigner.

Signing is local and offline: sign_* returns (tx_type, tx_info_json, tx_hash, error). Sending is a
separate, explicit call so the nonce and rate-limit handling stays in one place (lighter_exchange).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Protocol

from .config import Creds, SecretFilter, scrub
from .envs import Env


@dataclass
class Signed:
    tx_type: int
    tx_info: str
    tx_hash: str


class SignError(Exception):
    pass


class SendError(Exception):
    """The exchange answered, but not with success. `status` is the HTTP status, `code` Lighter's code."""

    def __init__(self, status: int, code: int | None, message: str):
        super().__init__(f"HTTP {status} code {code}: {message}")
        self.status, self.code, self.message = status, code, message


class SignerPort(Protocol):
    def check_client(self) -> str | None: ...
    def create_order(self, *, market_index: int, cid: int, base_amount: int, price: int, is_ask: bool,
                     post_only: bool, reduce_only: bool, expiry_ms: int, nonce: int) -> Signed: ...
    def modify_order(self, *, market_index: int, cid: int, base_amount: int, price: int, nonce: int) -> Signed: ...
    def cancel_order(self, *, market_index: int, cid: int, nonce: int) -> Signed: ...
    def cancel_all(self, *, market_index: int | None, nonce: int) -> Signed: ...
    def update_leverage(self, *, market_index: int, leverage: float, nonce: int) -> Signed: ...
    def auth_token(self, ttl_s: int) -> str: ...
    async def send(self, signed: list[Signed]) -> dict: ...
    async def close(self) -> None: ...


class SdkSigner:
    """Real signer. `lighter` is imported here, nowhere else."""

    def __init__(self, env: Env, creds: Creds):
        import lighter                                    # noqa: PLC0415
        from lighter.nonce_manager import NonceManagerType  # noqa: PLC0415
        self._lighter = lighter
        self.env = env
        self.creds = creds
        try:
            self.client = lighter.SignerClient(
                url=env.rest, account_index=creds.account_index,
                api_private_keys={creds.api_key_index: creds.private_key()},
                nonce_management_type=NonceManagerType.NONE, chain_id=env.chain_id)
        except Exception as e:  # noqa: BLE001 - the native library's text is not ours to trust: scrub it
            raise SignError(f"signer could not be created: {scrub(str(e))[:200]}") from None
        self.api_key_index = creds.api_key_index

    def check_client(self) -> str | None:
        return self.client.check_client()

    def _wrap(self, res) -> Signed:
        tx_type, tx_info, tx_hash, err = res
        if err:
            raise SignError(scrub(str(err)))
        return Signed(int(tx_type), tx_info, tx_hash)

    def create_order(self, *, market_index, cid, base_amount, price, is_ask, post_only, reduce_only,
                     expiry_ms, nonce) -> Signed:
        c = self.client
        return self._wrap(c.sign_create_order(
            market_index=market_index, client_order_index=cid, base_amount=base_amount, price=price,
            is_ask=is_ask, order_type=c.ORDER_TYPE_LIMIT,
            time_in_force=c.ORDER_TIME_IN_FORCE_POST_ONLY if post_only else c.ORDER_TIME_IN_FORCE_IMMEDIATE_OR_CANCEL,
            reduce_only=reduce_only, trigger_price=c.NIL_TRIGGER_PRICE,
            order_expiry=expiry_ms if post_only else c.DEFAULT_IOC_EXPIRY,
            self_trade_behavior_mode=c.SELF_TRADE_BEHAVIOR_EXPIRE_TAKER,
            self_trade_equality_mode=c.SELF_TRADE_EQUALITY_ACCOUNT_INDEX,
            nonce=nonce, api_key_index=self.api_key_index))

    def modify_order(self, *, market_index, cid, base_amount, price, nonce) -> Signed:
        c = self.client
        return self._wrap(c.sign_modify_order(
            market_index=market_index, order_index=cid, base_amount=base_amount, price=price,
            self_trade_behavior_mode=c.SELF_TRADE_BEHAVIOR_EXPIRE_TAKER,
            self_trade_equality_mode=c.SELF_TRADE_EQUALITY_ACCOUNT_INDEX,
            nonce=nonce, api_key_index=self.api_key_index))

    def cancel_order(self, *, market_index, cid, nonce) -> Signed:
        return self._wrap(self.client.sign_cancel_order(
            market_index=market_index, order_index=cid, nonce=nonce, api_key_index=self.api_key_index))

    def cancel_all(self, *, market_index, nonce) -> Signed:
        """Immediate cancel-all (the Go signer requires time == 0 for TIF immediate); one market or all."""
        c = self.client
        return self._wrap(c.sign_cancel_all_orders(
            time_in_force=c.CANCEL_ALL_TIF_IMMEDIATE, timestamp_ms=0,
            cancel_all_market_index=c.NIL_MARKET_INDEX if market_index is None else market_index,
            nonce=nonce, api_key_index=self.api_key_index))

    def update_leverage(self, *, market_index, leverage, nonce) -> Signed:
        c = self.client
        imf = int(10_000 / leverage)
        return self._wrap(c.sign_update_leverage(
            market_index, imf, c.CROSS_MARGIN_MODE, nonce=nonce, api_key_index=self.api_key_index))

    def auth_token(self, ttl_s: int) -> str:
        tok, err = self.client.create_auth_token_with_expiry(ttl_s, api_key_index=self.api_key_index)
        if err:
            raise SignError(scrub(str(err)))
        SecretFilter.register(tok)                 # an auth token is a credential too: never logged
        return tok

    async def send(self, signed: list[Signed]) -> dict:
        L = self._lighter
        try:
            if len(signed) == 1:
                r = await self.client.send_tx(tx_type=signed[0].tx_type, tx_info=signed[0].tx_info)
                return {"code": r.code, "message": r.message, "tx_hash": [r.tx_hash],
                        "predicted_execution_time_ms": r.predicted_execution_time_ms,
                        "volume_quota_remaining": r.volume_quota_remaining}
            r = await self.client.send_tx_batch([s.tx_type for s in signed], [s.tx_info for s in signed])
            return {"code": r.code, "message": r.message, "tx_hash": list(r.tx_hash),
                    "predicted_execution_time_ms": r.predicted_execution_time_ms,
                    "volume_quota_remaining": r.volume_quota_remaining}
        except L.exceptions.ApiException as e:
            body = e.data if e.data is not None else e.body
            code, msg = None, str(e.reason or "")
            try:
                d = body if isinstance(body, dict) else json.loads(body or "{}")
                code = d.get("code", None)
                msg = d.get("message", msg) or msg
            except (ValueError, AttributeError, TypeError):
                msg = str(body)[:200]
            raise SendError(int(e.status or 0), code, str(msg)[:300]) from None

    async def close(self) -> None:
        await self.client.close()
