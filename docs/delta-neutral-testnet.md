# Pair bot: testnet setup (Jenson does every step with keys)

Claude never creates accounts, never sees a seed phrase or a wallet key, and never places a mainnet order.
You create both accounts and both trading keys, and put them in `.env` yourself. Test money only.
The bot takes TRADING keys only: it refuses to start if `.env` holds any wallet (L1) key or seed phrase
(names like `ETH_PRIVATE_KEY`, `L1_PRIVATE_KEY`, `MNEMONIC`).

## 1. TxFlow testnet

Follow `docs/txflow-setup.md` (written by the market-maker build): connect your wallet on the TxFlow testnet,
get test USDC from the faucet, approve an agent key for trading. TxFlow's agent key "can only trade" (TxFlow docs).
It ends with three `.env` lines:

```
TXFLOW_ENV=txflow_testnet
TXFLOW_ACCOUNT_ADDRESS=0x...        # your account (wallet) address
TXFLOW_AGENT_PRIVATE_KEY=0x...      # the AGENT key, never your wallet's own key
```

## 2. Lighter on Robinhood Chain testnet (the hedge venue)

Follow `docs/testnet-setup.md` sections 2-4 and 8 (the market-maker build): the RH testnet is
`https://api.rh-testnet.lighter.xyz`, a separate exchange with its own account and API key (index 4..254; RH also
reserves 157). Then:

```
LIGHTER_ENV=rh_testnet
LIGHTER_ACCOUNT_INDEX=<your RH testnet account index>
LIGHTER_API_KEY_INDEX=5
LIGHTER_API_PRIVATE_KEY=<the API key's private key>
```

Lighter has no trade-only key: an API key can sign a SECURE withdrawal, which only ever pays out to the account's
own L1 wallet. Put that wallet's address in the config (`dn.hedge_l1_address`, below); the bot reads the account's
L1 wallet at start and refuses to run if they differ.

Not confirmed (section 9 of docs/testnet-setup.md): whether an RH testnet app and test USDG exist. If they do not,
hedge on Hyperliquid testnet instead (`dn.hedge_env: hl_testnet`, `HL_ENV`, `HL_ACCOUNT_ADDRESS`,
`HL_AGENT_PRIVATE_KEY`; its faucet needs a prior mainnet deposit from the same wallet). Hyperliquid is a
paper/testnet fallback only: live refuses it.

## 3. Config

Create `config.dn.yaml` (git-ignored):

```yaml
mode: testnet
env: txflow_testnet
capital_usd: 250              # TxFlow test collateral
markets: [BTC, ETH, SOL]
dn:
  hedge_env: rh_testnet
  hedge_l1_address: "0x..."   # the wallet that owns the Lighter account
  hedge_capital_usd: 250
  leverage: {txflow: 5, hedge: 5}
  turnover: active            # more events to watch per hour
  carry: {entry_confirm_h: 1, tau_h: 2}   # testnet funding is not the point: get positions sooner
```

## 4. Run

| Step | Command | Pass when |
|---|---|---|
| Check | `.venv\Scripts\python.exe -m lbot.dn check` | `mode testnet: gate OPEN` |
| Selftest | `.venv\Scripts\python.exe -m lbot.dn selftest` | every row PASS (row 2 includes the L1-wallet check; the TxFlow row is SKIP until its pair step lands) |
| Pair run | `.venv\Scripts\python.exe tools\make_dn_shortcuts.py`, then `explorer.exe dn-testnet.lnk` | runs 24 h |
| Watch | `.venv\Scripts\python.exe -m lbot.ctl --to dn-testnet status` (`pos`, `orders`, `ledger`) | net delta ~0 after each fill; `req` well under 60/60 |
| Drills | create `STOP` (orders cancelled, positions kept, log says so), delete it, restart the bot: still paused until `resume`; then `kill`, `resume`; then `exit` | each does what it says |
| Deleverage drill | `leverage: {txflow: 20, hedge: 20}` for an hour | trims appear in `status` (`DELEVER`), both legs shrink together, `pos` net ~0 |
| Report | `.venv\Scripts\python.exe -m lbot.dn report logs\dn-testnet` | 0 unexplained forced flattens; hedge delay median < 1.5 s |

Tell Claude when `.env` is ready; the selftest and the run do the rest. Never paste keys into the chat.
