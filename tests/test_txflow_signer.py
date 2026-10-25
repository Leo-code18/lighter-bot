"""TxFlow signing against the test vectors published on docs.txflow.com/api/signing (25 Oct 2026).
Throwaway key 0xabab...ab (address 0xe239cdc5fbe977a8a141b72194d3cf8c41bc5bc6), testnet domain."""
import pytest

from lbot import txflow_signer as ts

KEY = "ab" * 32
ADDR = "0xe239cdc5fbe977a8a141b72194d3cf8c41bc5bc6"
ORDER = {"type": "order", "grouping": "na",
         "orders": [{"a": 1, "b": True, "p": "50000.0", "s": "0.01", "r": False, "t": {"limit": {"tif": "Gtc"}}}]}


def test_domain_separators_match_the_docs():
    assert ts.domain_separator("TxFlow-Testnet", 2511).hex() == \
        "839dd579adc05b1545a37213db5dd3dc6928532ddf73dfa1b53f647421060a8f"
    assert ts.domain_separator("TxFlow-Mainnet", 869).hex() == \
        "878a21f7c464d592bad925771b5ab6f52897c4321b30eb6cfdf4ea55c749ad8d"


def test_msgpack_bytes_and_connection_id():
    assert ts.dumps_canonical(ORDER).hex() == (
        "82a867726f7570696e67a26e61a66f72646572739186a16101a162c3a170a735303030302e30a173a4302e3031a172c2"
        "a17481a56c696d697481a3746966a3477463")
    assert ts.connection_id(ORDER, 1700000000000).hex() == \
        "6546d1c3acf430a28a0b2552c66e985f6543646660874734732ae9e9daf4d806"


def test_order_signature_vector():
    h = ts.agent_signing_hash(ORDER, 1700000000000, "TxFlow-Testnet", 2511)
    assert h.hex() == "eae1ae63709636fb9567accd33bc5dd2717bfac4d97e9a853f91c7fb391e1cc6"
    s = ts.AgentSigner(KEY, "TxFlow-Testnet", 2511)
    assert s.address.lower() == ADDR
    sig = s.sign_hash(h)
    assert sig == {"r": "0x4064848dd881985c52dacdc00f7046f1010f7f370e34620d36fcf3b2d1ecb3e0",
                   "s": "0x25c45ad67b9506ac653fc3658f47aa8b6002bfa86a31ae619b334d71aa8b4f6f", "v": 27}


def test_approve_agent_struct_hash_vector():
    h = ts.approve_agent_struct_hash("TxFlow-Testnet", 2511, "0x0202020202020202020202020202020202020202",
                                     "my-trading-bot", 2000)
    assert h.hex() == "bb5293971660f3252f455b6debbda781841fb23bd45cbbf0199c4de5250573b9"
    signing = ts.keccak(b"\x19\x01" + ts.domain_separator("TxFlow-Testnet", 2511) + h)
    assert signing.hex() == "1df22801b48ae1402ad36b244aa245fd6e842fa5fef2c40819b1e6c661cd2212"
    sig = ts.AgentSigner(KEY, "TxFlow-Testnet", 2511).sign_hash(signing)
    assert sig["r"] == "0x4431d4afb9fcd0dcd619afd55a7044cc26cb0ee1d436a1b06d836da217842ead"
    assert sig["s"] == "0x54a0755ee3d8c241235a1828a2be732d72e9c152b5de25fc7c169966de4210f7" and sig["v"] == 27


def test_testnet_signature_differs_from_mainnet():
    a = ts.agent_signing_hash(ORDER, 1700000000000, "TxFlow-Testnet", 2511)
    b = ts.agent_signing_hash(ORDER, 1700000000000, "TxFlow-Mainnet", 869)
    assert a != b


def test_order_body_key_order_and_strings():
    body = ts.order_body(1, True, ts.fmt_decimal(80000.1, 1), ts.fmt_decimal(0.0012, 4), False, "Alo", "lb123")
    assert list(body) == ["a", "b", "p", "s", "r", "t", "c", "m"]
    assert body["p"] == "80000.1" and body["s"] == "0.0012" and body["a"] == 1 and isinstance(body["a"], int)


def test_signer_never_shows_its_key():
    s = ts.AgentSigner(KEY, "TxFlow-Testnet", 2511)
    assert KEY not in repr(s) and KEY not in str(s)
    with pytest.raises(ts.SignError) as e:
        ts.AgentSigner("zz" * 32, "TxFlow-Testnet", 2511)
    assert "zz" not in str(e.value)


def test_typed_data_for_the_owners_wallet():
    td = ts.approve_agent_typed_data("TxFlow-Testnet", 2511, "0x0202020202020202020202020202020202020202",
                                     "lbot", 5, signature_chain_id=42161)
    assert td["domain"]["chainId"] == 42161 and td["message"]["chainId"] == 2511
    assert [f["name"] for f in td["types"]["ApproveAgent"]] == ["txflowNetwork", "chainId", "apiVersion",
                                                                "agentAddress", "agentName", "nonce"]
