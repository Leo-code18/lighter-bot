"""TxFlow account setup helper for Jenson: a local page (http://127.0.0.1:8765) that

  * shows the account and agent from .env (the agent ADDRESS only; the key never leaves this process),
  * checks the account on TxFlow: exists / eligible / access code / balance / which account the agent serves,
  * testnet only: asks the faucet for test USDC for YOUR account (POST /request-fund),
  * builds the ApproveAgent message for YOUR wallet (MetaMask) to sign, checks the signature is from the
    .env account, and forwards that one action to TxFlow; "Revoke agent" sends the same with the zero address.

It never signs anything itself, never sees the wallet's key, and forwards nothing but approveAgent for the
.env agent (or its revocation). Bound to 127.0.0.1, every call needs the page's one-time token.

Usage:  .venv\\Scripts\\python.exe tools\\txflow_setup.py      (then follow docs/txflow-setup.md)
"""
from __future__ import annotations

import json
import secrets
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402
from eth_keys import keys  # noqa: E402
from eth_utils import keccak, to_checksum_address  # noqa: E402

from lbot.envs import ENVS  # noqa: E402
from lbot.txflow_signer import (AgentSigner, approve_agent_struct_hash, approve_agent_typed_data,  # noqa: E402
                                domain_separator)

PORT = 8765
ZERO = "0x0000000000000000000000000000000000000000"
API_VERSION_HEADER = "2026-08-16"


def load() -> dict:
    vals = dotenv_values(ROOT / ".env")
    env_name = (vals.get("TXFLOW_ENV") or "").strip()
    if env_name not in ENVS or ENVS[env_name].venue != "txflow":
        raise SystemExit("set TXFLOW_ENV=txflow_testnet (or txflow) in .env first (docs/txflow-setup.md)")
    acct = (vals.get("TXFLOW_ACCOUNT_ADDRESS") or "").strip()
    pk = (vals.get("TXFLOW_AGENT_PRIVATE_KEY") or "").strip()
    if not (acct.startswith("0x") and len(acct) == 42):
        raise SystemExit("TXFLOW_ACCOUNT_ADDRESS in .env must be your MAIN wallet address (0x...)")
    if not pk:
        raise SystemExit("TXFLOW_AGENT_PRIVATE_KEY is empty in .env (docs/txflow-setup.md, step 1)")
    env = ENVS[env_name]
    agent = AgentSigner(pk, env.eip712_name, env.chain_id).address    # only the address is kept
    del pk
    if agent.lower() == acct.lower():
        raise SystemExit("the agent key is your main wallet's key: use a SEPARATE account for the agent")
    return {"env": env_name, "rest": env.rest, "network": env.eip712_name, "chainId": env.chain_id,
            "testnet": not env.real_money, "account": to_checksum_address(acct), "agent": agent,
            "agentName": "lbot"}


CFG: dict = {}
TOKEN = secrets.token_urlsafe(16)


def tx_post(path: str, body: dict) -> tuple[int, object]:
    req = urllib.request.Request(CFG["rest"] + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "x-api-version": API_VERSION_HEADER})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            status = r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    try:
        return status, json.loads(raw or b"null")
    except ValueError:
        return status, raw.decode(errors="replace")[:300]


def info(body: dict):
    _, d = tx_post("/info", body)
    return d.get("data") if isinstance(d, dict) and d.get("success") else d


def status() -> dict:
    a = CFG["account"]
    out = {}
    for name, path, body in (("accountStatus", "/account-status", {"type": "accountStatus", "user": a}),
                             ("accessCode", "/account-status", {"type": "accessCodeStatus", "user": a})):
        _, d = tx_post(path, body)
        out[name] = d.get("data") if isinstance(d, dict) and "data" in d else d
    st = info({"type": "clearinghouseState", "user": a, "accountType": "perp"})
    out["accountValue"] = (st or {}).get("marginSummary", {}).get("accountValue") if isinstance(st, dict) else st
    out["agentOwner"] = info({"type": "agentOwner", "agent": CFG["agent"]})
    out["approvedAgents"] = info({"type": "approvedAgents", "user": a})
    return out


def approve(body: dict) -> tuple[int, object]:
    """Check the wallet's signature and forward approveAgent (or its revocation) for the .env agent only."""
    msg, sig, wallet_chain = body["message"], body["signature"], int(body["signatureChainId"])
    agent = to_checksum_address(msg["agentAddress"])
    if agent not in (CFG["agent"], ZERO):
        return 400, {"error": "refused: that is not the agent address from .env"}
    if (msg["txflowNetwork"], int(msg["chainId"]), int(msg["apiVersion"])) != (CFG["network"], CFG["chainId"], 1):
        return 400, {"error": "refused: wrong network in the message"}
    nonce = int(msg["nonce"])
    if abs(nonce - time.time() * 1000) > 10 * 60_000:
        return 400, {"error": "refused: stale message, build a new one"}
    h = keccak(b"\x19\x01" + domain_separator(CFG["network"], wallet_chain)
               + approve_agent_struct_hash(CFG["network"], CFG["chainId"], agent, msg["agentName"], nonce))
    raw = bytes.fromhex(sig[2:] if sig.startswith("0x") else sig)
    if len(raw) != 65:
        return 400, {"error": "refused: signature is not 65 bytes"}
    r, s, v = int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:64], "big"), raw[64]
    v = v - 27 if v >= 27 else v
    signer = keys.Signature(vrs=(v, r, s)).recover_public_key_from_msg_hash(h).to_checksum_address()
    if signer != CFG["account"]:
        return 400, {"error": f"refused: signed by {signer}, not by TXFLOW_ACCOUNT_ADDRESS {CFG['account']}"}
    action = {"type": "approveAgent", "txflowNetwork": CFG["network"], "chainId": CFG["chainId"], "apiVersion": 1,
              "agentAddress": agent, "agentName": msg["agentName"], "nonce": nonce}
    env = {"action": action, "signature": {"r": "0x%064x" % r, "s": "0x%064x" % s, "v": 27 + v},
           "nonce": nonce, "vaultAddress": None, "signatureChainId": wallet_chain}
    return tx_post("/exchange", env)


PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>TxFlow agent setup</title>
<style>body{font:15px system-ui,sans-serif;max-width:760px;margin:24px auto;padding:0 16px;color:#222}
button{font-size:15px;padding:8px 14px;margin:4px 6px 4px 0}pre{background:#f4f4f4;padding:10px;white-space:pre-wrap}
.warn{background:#fff3cd;padding:8px}.ok{color:#0a7a2a}.bad{color:#b00020}code{background:#eee;padding:1px 4px}</style>
</head><body><h2>TxFlow agent setup (<span id=net></span>)</h2>
<p>Account (.env): <code id=acct></code><br>Bot agent (.env, address only): <code id=agent></code></p>
<p class=warn>Sign only with your <b>main</b> account in MetaMask. The message you approve must say
<b>agentAddress</b> = the bot agent above. Nothing here can move your funds.</p>
<button id=connect>1. Connect MetaMask</button> <span id=wallet></span><br>
<button id=refresh>2. Check status</button>
<button id=faucet>3. Get testnet USDC</button>
<button id=approve>4. Approve the bot agent</button>
<button id=revoke>Revoke the bot agent</button>
<pre id=out>...</pre>
<script>
const T = "__TOKEN__"; let CFG = null, wallet = null;
const out = (x) => document.getElementById('out').textContent = typeof x === 'string' ? x : JSON.stringify(x, null, 2);
async function api(p, body) {
  const r = await fetch(p + '?t=' + T, {method: body ? 'POST' : 'GET', headers: {'Content-Type': 'application/json'},
                                      body: body ? JSON.stringify(body) : undefined});
  return r.json();
}
(async () => {
  CFG = await api('/api/config');
  document.getElementById('net').textContent = CFG.network + (CFG.testnet ? ' (test money)' : ' (REAL MONEY)');
  document.getElementById('acct').textContent = CFG.account;
  document.getElementById('agent').textContent = CFG.agent;
  if (!CFG.testnet) document.getElementById('faucet').disabled = true;
})();
document.getElementById('connect').onclick = async () => {
  if (!window.ethereum) return out('MetaMask not found in this browser.');
  const accts = await window.ethereum.request({method: 'eth_requestAccounts'});
  wallet = accts[0];
  const same = wallet.toLowerCase() === CFG.account.toLowerCase();
  document.getElementById('wallet').innerHTML = same ? '<span class=ok>connected ' + wallet + '</span>'
    : '<span class=bad>connected ' + wallet + ' but .env says ' + CFG.account + ': switch account in MetaMask</span>';
};
document.getElementById('refresh').onclick = async () => out(await api('/api/status', {}));
document.getElementById('faucet').onclick = async () => out(await api('/api/faucet', {}));
async function sign(agent) {
  if (!wallet) return out('Connect MetaMask first.');
  if (wallet.toLowerCase() !== CFG.account.toLowerCase()) return out('Wrong MetaMask account: switch to ' + CFG.account);
  const chainId = parseInt(await window.ethereum.request({method: 'eth_chainId'}), 16);
  const typed = await api('/api/typed-data', {signatureChainId: chainId, agent: agent});
  let sig;
  try {
    sig = await window.ethereum.request({method: 'eth_signTypedData_v4', params: [wallet, JSON.stringify(typed)]});
  } catch (e) { return out('Not signed: ' + (e.message || e)); }
  out(await api('/api/approve', {message: typed.message, signature: sig, signatureChainId: chainId}));
}
document.getElementById('approve').onclick = () => sign(CFG.agent);
document.getElementById('revoke').onclick = () => {
  if (confirm('Revoke the bot agent? The bot will no longer be able to trade until you approve again.'))
    sign('0x0000000000000000000000000000000000000000');
};
</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def _send(self, code: int, obj, ctype="application/json"):
        data = obj.encode() if isinstance(obj, str) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _authed(self) -> bool:
        return parse_qs(urlparse(self.path).query).get("t", [""])[0] == TOKEN

    def log_message(self, *a):          # keep the console quiet
        pass

    def do_GET(self):
        p = urlparse(self.path).path
        if not self._authed():
            return self._send(403, {"error": "open the link printed in the console"})
        if p == "/":
            return self._send(200, PAGE.replace("__TOKEN__", TOKEN), "text/html; charset=utf-8")
        if p == "/api/config":
            return self._send(200, {k: CFG[k] for k in ("env", "network", "chainId", "testnet", "account", "agent")})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        p = urlparse(self.path).path
        if not self._authed():
            return self._send(403, {"error": "bad token"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n < 100_000 else {}
            if p == "/api/status":
                return self._send(200, status())
            if p == "/api/faucet":
                if not CFG["testnet"]:
                    return self._send(400, {"error": "the faucet is testnet only"})
                code, d = tx_post("/request-fund", {"address": CFG["account"]})
                return self._send(200, {"http": code, "reply": d})
            if p == "/api/typed-data":
                agent = to_checksum_address(body.get("agent") or CFG["agent"])
                if agent not in (CFG["agent"], ZERO):
                    return self._send(400, {"error": "only the .env agent (or revoking it)"})
                return self._send(200, approve_agent_typed_data(
                    CFG["network"], CFG["chainId"], agent, CFG["agentName"], int(time.time() * 1000),
                    signature_chain_id=int(body["signatureChainId"])))
            if p == "/api/approve":
                code, d = approve(body)
                return self._send(200 if code < 400 else code, {"http": code, "reply": d})
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": f"{type(e).__name__}: {e}"[:300]})
        self._send(404, {"error": "not found"})


def main() -> int:
    CFG.update(load())
    url = f"http://127.0.0.1:{PORT}/?t={TOKEN}"
    print(f"TxFlow setup for {CFG['network']}: account {CFG['account']}, bot agent {CFG['agent']}")
    print(f"open: {url}\n(Ctrl+C to stop)")
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
