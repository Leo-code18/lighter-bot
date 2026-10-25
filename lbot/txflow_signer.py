"""TxFlow signing (docs.txflow.com/api/signing, read 25 Oct 2026). The ONLY module that holds the TxFlow
agent key. Verified against the docs' test vectors (tests/test_txflow_signer.py).

Two flows, one digest `keccak256(0x19 0x01 || domainSeparator || structHash)`:
  * agent flow (orders, cancels, modify2, updateLeverage): MessagePack of the action WITHOUT `type`, as a
    map in the node's key order, then nonce as 8 bytes big-endian, then the vault flag 0x00;
    connectionId = keccak of that; structHash = Agent(txflowNetwork, chainId, apiVersion, connectionId).
  * direct flow (approveAgent and fund movements): signed by the ACCOUNT key in the owner's wallet, never
    here. This module only builds the typed data for that (approve_agent_typed_data) so tests can check it.
Signatures are low-S with v = 27/28.
"""
from __future__ import annotations

from typing import Any

import msgpack
from eth_keys import keys
from eth_utils import keccak, to_canonical_address

DOMAIN_TYPE = b"EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
AGENT_TYPE = b"Agent(string txflowNetwork,uint32 chainId,uint32 apiVersion,bytes32 connectionId)"
APPROVE_AGENT_TYPE = (b"ApproveAgent(string txflowNetwork,uint32 chainId,uint32 apiVersion,address agentAddress,"
                      b"string agentName,uint64 nonce)")
API_VERSION = 1
SECP256K1_N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141


def _u256(x: int) -> bytes:
    return int(x).to_bytes(32, "big")


def domain_separator(name: str, chain_id: int, version: str = "1") -> bytes:
    return keccak(keccak(DOMAIN_TYPE) + keccak(name.encode()) + keccak(version.encode()) + _u256(chain_id)
                  + b"\x00" * 32)


def connection_id(action: dict, nonce: int, vault: str | None = None) -> bytes:
    body = {k: v for k, v in action.items() if k != "type"}
    data = msgpack.packb(body, use_bin_type=True)
    data += int(nonce).to_bytes(8, "big")
    data += b"\x00" if vault is None else b"\x01" + to_canonical_address(vault)
    return keccak(data)


def agent_signing_hash(action: dict, nonce: int, network: str, chain_id: int, vault: str | None = None) -> bytes:
    cid = connection_id(action, nonce, vault)
    struct = keccak(keccak(AGENT_TYPE) + keccak(network.encode()) + _u256(chain_id) + _u256(API_VERSION) + cid)
    return keccak(b"\x19\x01" + domain_separator(network, chain_id) + struct)


def approve_agent_struct_hash(network: str, chain_id: int, agent: str, name: str | None, nonce: int) -> bytes:
    return keccak(keccak(APPROVE_AGENT_TYPE) + keccak(network.encode()) + _u256(chain_id) + _u256(API_VERSION)
                  + b"\x00" * 12 + to_canonical_address(agent) + keccak((name or "").encode()) + _u256(nonce))


def approve_agent_typed_data(network: str, chain_id: int, agent: str, name: str, nonce: int,
                             signature_chain_id: int | None = None) -> dict:
    """eth_signTypedData_v4 payload for the OWNER's wallet. A wallet that forces its connected chain signs
    with signatureChainId in the domain (the struct keeps the business chainId), per the TxFlow docs."""
    return {
        "types": {
            "EIP712Domain": [{"name": "name", "type": "string"}, {"name": "version", "type": "string"},
                             {"name": "chainId", "type": "uint256"},
                             {"name": "verifyingContract", "type": "address"}],
            "ApproveAgent": [{"name": "txflowNetwork", "type": "string"}, {"name": "chainId", "type": "uint32"},
                             {"name": "apiVersion", "type": "uint32"}, {"name": "agentAddress", "type": "address"},
                             {"name": "agentName", "type": "string"}, {"name": "nonce", "type": "uint64"}],
        },
        "primaryType": "ApproveAgent",
        "domain": {"name": network, "version": "1", "chainId": signature_chain_id or chain_id,
                   "verifyingContract": "0x0000000000000000000000000000000000000000"},
        "message": {"txflowNetwork": network, "chainId": chain_id, "apiVersion": API_VERSION,
                    "agentAddress": agent, "agentName": name, "nonce": nonce},
    }


class SignError(Exception):
    pass


class _Hidden:
    """Holds the key object; its repr never shows the key (eth_keys' own repr is the hex key)."""
    __slots__ = ("k",)

    def __init__(self, k):
        self.k = k

    def __repr__(self) -> str:
        return "<hidden>"

    __str__ = __repr__


class AgentSigner:
    """Signs agent-flow actions. The key never leaves this object (repr hidden, no getter)."""
    __slots__ = ("_key", "address", "network", "chain_id")

    def __init__(self, private_key_hex: str, network: str, chain_id: int):
        h = private_key_hex[2:] if private_key_hex.startswith("0x") else private_key_hex
        try:
            self._key = _Hidden(keys.PrivateKey(bytes.fromhex(h)))
        except Exception:  # noqa: BLE001 - never echo the bad value
            raise SignError("TxFlow agent key is not a 32-byte hex private key") from None
        self.address = self._key.k.public_key.to_checksum_address()
        self.network = network
        self.chain_id = chain_id

    def __repr__(self) -> str:
        return f"AgentSigner(address={self.address}, network={self.network}, key=<hidden>)"

    def sign_hash(self, h: bytes) -> dict:
        sig = self._key.k.sign_msg_hash(h)
        r, s, v = sig.r, sig.s, sig.v
        if s > SECP256K1_N // 2:                       # canonical low-S (the node rejects high-S)
            s = SECP256K1_N - s
            v ^= 1
        return {"r": "0x" + r.to_bytes(32, "big").hex(), "s": "0x" + s.to_bytes(32, "big").hex(), "v": 27 + v}

    def envelope(self, action: dict, nonce: int) -> dict:
        """The signed /exchange request body for an agent-flow action (no vault)."""
        h = agent_signing_hash(action, nonce, self.network, self.chain_id)
        return {"action": action, "signature": self.sign_hash(h), "nonce": nonce, "vaultAddress": None}


def order_action(orders: list[dict]) -> dict:
    """`order` action; each body must already be in node key order a, b, p, s, r, t, c, m."""
    return {"type": "order", "grouping": "na", "orders": orders}


def order_body(asset: int, is_buy: bool, price: str, size: str, reduce_only: bool, tif: str, cloid: str,
               margin_mode: str = "cross") -> dict:
    return {"a": int(asset), "b": bool(is_buy), "p": price, "s": size, "r": bool(reduce_only),
            "t": {"limit": {"tif": tif}}, "c": cloid, "m": margin_mode}


def modify_action(oid: int, price: str, size: str) -> dict:
    return {"type": "modify2", "order": {"o": int(oid), "p": price, "s": size}}


def cancel_by_cloid_action(cancels: list[tuple[int, str]]) -> dict:
    return {"type": "cancelByCloid", "cancels": [{"asset": int(a), "cloid": c} for a, c in cancels]}


def cancel_action(cancels: list[tuple[int, int]]) -> dict:
    return {"type": "cancel", "cancels": [{"a": int(a), "o": int(o)} for a, o in cancels]}


def update_leverage_action(asset: int, leverage: int, margin_mode: str = "cross") -> dict:
    return {"type": "updateLeverage", "asset": int(asset), "leverage": int(leverage), "marginMode": margin_mode}


def fmt_decimal(x: float, decimals: int) -> str:
    """Prices/sizes are hashed exactly as written: always render with the market's fixed decimals."""
    return f"{x:.{max(0, decimals)}f}"


def dumps_canonical(obj: Any) -> bytes:   # for tests and debugging only
    return msgpack.packb({k: v for k, v in obj.items() if k != "type"}, use_bin_type=True)
