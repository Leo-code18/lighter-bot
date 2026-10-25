# Pair bot: testnet setup (Jenson does every step with keys)

Claude never creates accounts, never sees a seed phrase or the account key, and never places a mainnet order.
You create both accounts and both agent (API) keys, and put them in `.env` yourself. Test money only.

## 1. TxFlow testnet

Follow `docs/txflow-setup.md` (written by the market-maker build): connect your wallet on the TxFlow testnet,
get test USDC from the faucet, approve an agent key for trading. It ends with three `.env` lines:

```
TXFLOW_ENV=txflow_testnet
TXFLOW_ACCOUNT_ADDRESS=0x...        # your account (wallet) address
TXFLOW_AGENT_PRIVATE_KEY=0x...      # the AGENT key, never your wallet's own key
```

## 2. Hyperliquid testnet

| Step | Do |
|---|---|
| 1 | The testnet faucet only pays an address that has **deposited on Hyperliquid mainnet** with the same wallet (docs, 25 Oct 2026). If you have not, deposit the minimum on mainnet first (that is real money; it stays yours) |
| 2 | Open https://app.hyperliquid-testnet.xyz, connect the same wallet, and claim mock USDC from the faucet page (`/drip`, 1,000 USDC) |
| 3 | Open the **API** page, generate an API wallet named `lbot-dn`, set "valid until" (max 180 days), authorize it with your wallet. Copy its private key when shown |
| 4 | Add to `.env` (same folder as this repo; it is git-ignored): |

```
HL_ENV=hl_testnet
HL_ACCOUNT_ADDRESS=0x...            # your wallet address (the account), NOT the API wallet's address
HL_AGENT_PRIVATE_KEY=0x...          # the API wallet's key
```

The bot refuses to start if `HL_AGENT_PRIVATE_KEY` is your account's own key.

## 3. Config

Create `config.dn.yaml` (git-ignored):

```yaml
mode: testnet
env: txflow_testnet
capital_usd: 500          # test collateral per venue the limits are sized for
markets: [BTC, ETH, SOL]
dn:
  hedge_env: hl_testnet
  notional_usd: 300       # small: $300 per leg
  turnover: active        # more events to watch per hour
risk:
  max_gross_usd: 400
  max_inventory_usd: 300
  max_order_usd: 150
  daily_loss_usd: 20
```
and lower `dn.entry.slice_usd` to 100 (`entry: {slice_usd: 100}`).

## 4. Run

| Step | Command | Pass when |
|---|---|---|
| Check | `.venv\Scripts\python.exe -m lbot.dn check` | `mode testnet: gate OPEN` |
| Selftest | `.venv\Scripts\python.exe -m lbot.dn selftest` | every row PASS (TxFlow row SKIP until its adapter lands) |
| Pair run | `.venv\Scripts\python.exe tools\make_dn_shortcuts.py`, then `explorer.exe dn-testnet.lnk` | runs 24 h |
| Watch | `.venv\Scripts\python.exe -m lbot.ctl --to dn-testnet status` (`pos`, `orders`, `ledger`) | net delta ~0 after each fill |
| Drills | create `STOP` (orders cancelled, positions kept, log says so), delete it, `resume`; then `kill`, `resume`; then `exit` | each does what it says |
| Report | `.venv\Scripts\python.exe -m lbot.dn report logs\dn-testnet` | 0 unexplained forced flattens; hedge delay median < 1.5 s |

Tell Claude when `.env` is ready; the selftest and the run do the rest. Never paste keys into the chat.
