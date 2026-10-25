"""tools/txflow_setup.py: the typed data a wallet signs hashes like our struct hash, and only an approveAgent for
the .env agent, signed by the .env account, is ever forwarded. Throwaway keys only; nothing leaves the test."""
import sys
import time
from pathlib import Path

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import txflow_setup as ts  # noqa: E402

from lbot.txflow_signer import approve_agent_struct_hash, approve_agent_typed_data, domain_separator  # noqa: E402
from eth_utils import keccak  # noqa: E402

MAIN = Account.from_key("0x" + "cd" * 32)          # stands in for the owner's wallet
AGENT = Account.from_key("0x" + "ab" * 32)


@pytest.fixture(autouse=True)
def cfg(monkeypatch):
    ts.CFG.clear()
    ts.CFG.update({"env": "txflow_testnet", "rest": "https://example.invalid", "network": "TxFlow-Testnet",
                   "chainId": 2511, "testnet": True, "account": MAIN.address, "agent": AGENT.address,
                   "agentName": "lbot"})
    sent = []
    monkeypatch.setattr(ts, "tx_post", lambda path, body: (sent.append((path, body)), (200, {"status": "ok"}))[1])
    return sent


def wallet_sign(typed, acct=MAIN):
    return acct.sign_message(encode_typed_data(full_message=typed)).signature.hex()


def test_wallet_hash_matches_our_struct_hash_with_signature_chain_id():
    n = int(time.time() * 1000)
    typed = approve_agent_typed_data("TxFlow-Testnet", 2511, AGENT.address, "lbot", n, signature_chain_id=42161)
    ours = keccak(b"\x19\x01" + domain_separator("TxFlow-Testnet", 42161)
                  + approve_agent_struct_hash("TxFlow-Testnet", 2511, AGENT.address, "lbot", n))
    # deterministic (RFC 6979) signatures: equal signatures mean the wallet signed exactly our digest
    signed = MAIN.unsafe_sign_hash(ours)
    assert MAIN.sign_message(encode_typed_data(full_message=typed)).signature == signed.signature


def test_good_approval_is_forwarded_once(cfg):
    typed = approve_agent_typed_data("TxFlow-Testnet", 2511, AGENT.address, "lbot", int(time.time() * 1000),
                                     signature_chain_id=1)
    code, _ = ts.approve({"message": typed["message"], "signature": wallet_sign(typed), "signatureChainId": 1})
    assert code == 200 and len(cfg) == 1
    path, env = cfg[0]
    assert path == "/exchange" and env["action"]["type"] == "approveAgent"
    assert env["action"]["agentAddress"] == AGENT.address and env["signatureChainId"] == 1


@pytest.mark.parametrize("bad", ["other_agent", "other_signer", "stale", "wrong_net"])
def test_anything_else_is_refused(cfg, bad):
    n = int(time.time() * 1000) - (3600_000 if bad == "stale" else 0)
    agent = Account.create().address if bad == "other_agent" else AGENT.address
    net = "TxFlow-Mainnet" if bad == "wrong_net" else "TxFlow-Testnet"
    typed = approve_agent_typed_data(net, 2511, agent, "lbot", n, signature_chain_id=1)
    signer = Account.from_key("0x" + "ef" * 32) if bad == "other_signer" else MAIN
    code, d = ts.approve({"message": typed["message"], "signature": wallet_sign(typed, signer),
                          "signatureChainId": 1})
    assert code == 400 and "refused" in d["error"] and not cfg


def test_revocation_of_the_agent_is_allowed(cfg):
    typed = approve_agent_typed_data("TxFlow-Testnet", 2511, ts.ZERO, "lbot", int(time.time() * 1000),
                                     signature_chain_id=1)
    code, _ = ts.approve({"message": typed["message"], "signature": wallet_sign(typed), "signatureChainId": 1})
    assert code == 200 and cfg[0][1]["action"]["agentAddress"] == ts.ZERO
