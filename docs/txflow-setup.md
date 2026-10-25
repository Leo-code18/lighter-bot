# TxFlow setup (Jenson does this; the bot never creates accounts, wallets or keys)

Goal: a TxFlow **testnet** account with test USDC, one **agent key** that can only trade, and a `.env`.
Testnet money is fake. About 15 minutes. Mainnet comes later and stays locked (section 6).

**Never paste a private key into a chat, a ticket or a screenshot.** Keys go into `.env` only.

## 0. Read first: the TxFlow Terms

| Clause (txflow.com/terms) | What it says | What it means for us |
|---|---|---|
| 1.3 | No services to people who reside in or are located in a restricted territory. **Singapore is on the list.** "We do not make exceptions." | TxFlow support told Jenson he is eligible. Get that **in writing**, naming where he lives, before mainnet. |
| 1.4 | No VPNs or proxies to get round the restrictions | Never run the bot through a VPN. |
| 3.1(l) | No bots or other automated access without TxFlow's **written and express permission** | The bot refuses live TxFlow unless `txflow.bot_permission_confirmed: true` **and** `txflow.permission_reference` names that written permission. |
| Points terms 3 | No volume farming, wash or self trades, multiple accounts, spoofing, or bots that game the points | One account. Genuine resting quotes only (post-only, one per side). The bot never trades with itself. |

Strictly read, 3.1(l) may also cover automated **reading** of TxFlow data, which paper mode does. Ask for written permission that covers reading data and running the market-making bot.

## 1. Two MetaMask accounts: main and agent

1. In MetaMask, add an account and name it **TxFlow main**. This account holds the money. Its key never goes into `.env`.
2. Add a second account and name it **TxFlow bot agent**. It will never hold money. It can only sign orders for the main account; it cannot withdraw or transfer.
3. Export the agent's private key: MetaMask, **TxFlow bot agent**, the three dots menu, **Account details**, **Show private key**. Enter your MetaMask password and copy the key.
4. Create or edit `.env` in the bot folder (next to `config.yaml`) and add:

```
TXFLOW_ENV=txflow_testnet
TXFLOW_ACCOUNT_ADDRESS=<address of TxFlow main, 0x...>
TXFLOW_AGENT_PRIVATE_KEY=<private key of TxFlow bot agent>
```

`TXFLOW_ENV` must match `env:` in the TxFlow config (step 4). Testnet keys can never reach mainnet: the signatures use a different domain, and the bot also checks the names.

## 2. Fund the testnet account and approve the agent (one wallet signature)

1. Open a terminal in the bot folder and run:

```bash
.venv\Scripts\python.exe tools\txflow_setup.py
```

2. Your browser opens a local page (`http://127.0.0.1:8765/?t=...`). The page shows your main account and the agent **address**, never the key.
3. Click **1. Connect MetaMask**, then pick **TxFlow main**. The page says "connected" in green.
4. Click **3. Get testnet USDC**. This is the TxFlow testnet faucet for your main address, which creates the testnet account. Wait about a minute.
5. Click **2. Check status**. You want `accountStatus.exists: true`, `eligible: true`, and an `accountValue` above 0.
6. Click **4. Approve the bot agent**. MetaMask shows an **ApproveAgent** message. Check that:
   - `agentAddress` equals the agent address on the page;
   - `txflowNetwork` is `TxFlow-Testnet`;
   - the name is `lbot`.

   Then click **Sign**. The page checks that the signature came from your main account, then sends that one message to TxFlow.
7. Click **2. Check status** again. `agentOwner.user` must be your main address. Stop the tool with Ctrl+C.

**Revoke the bot agent** on the same page removes the agent's right to trade, and needs one signature. Use it if the agent key may have leaked, then make a new agent account and repeat steps 1 and 2.

The page can only forward an ApproveAgent message for the `.env` agent, or the revocation of that agent. It never sees your MetaMask key and cannot move funds.

## 3. If something fails

| Message | Fix |
|---|---|
| `Please deposit first` | The faucet did not land yet: wait, then click Check status. |
| `Agent address is already used` | That agent is bound to another account: make a new agent account (step 1). |
| `Cannot approve self as agent` | `.env` has the main key as the agent key: use the separate agent account. |
| `signed by 0x..., not by TXFLOW_ACCOUNT_ADDRESS` | MetaMask is on the wrong account: switch to TxFlow main. |
| `User not in whitelist` or access code `required` | Ask TxFlow (Discord) for an access code. Mainnet trading also needs txflow.com/apply. |
| MetaMask refuses the chain id | Switch MetaMask to any network (Ethereum or Arbitrum). The page signs with that chain id, and TxFlow accepts it as `signatureChainId`. |

## 4. Config and the testnet selftest

1. Copy `config.example.yaml` to `config.txflow-testnet.yaml`. In the copy, change these lines (edit them where they already are; do not add a second `limits:` block):

```yaml
env: txflow_testnet
mode: testnet
limits:
  min_batch_gap_s: 1.0
  requests_per_min: 300
  reserve: 30
```

2. Run the lifecycle selftest (it places one tiny post-only order 2% away from the market, then removes it):

```bash
.venv\Scripts\python.exe -m lbot --config config.txflow-testnet.yaml selftest
```

Steps 1 to 6 must say PASS:
- a post-only order rests;
- modify2 changes the price and keeps the order id;
- modify2's size is the new total;
- cancel works;
- a crossing post-only order never rests or trades;
- CancelAll removes everything.

Step 7 joins the best bid with a tiny order and waits up to 90 s for a fill. If it fills, it checks the fill path and closes the position with a reduce-only IOC. If it does not fill, it says SKIP; run the selftest again later until step 7 has passed once.

Copy the "info:" line after step 3 into the report: it tells us how TxFlow reports sizes after a modify.

## 5. Run the bot on testnet

1. Make a shortcut once:

```bash
.venv\Scripts\python.exe tools\make_shortcuts.py --testnet-config config.txflow-testnet.yaml
```

2. Start it from Explorer (double-click `lbot-testnet-config.txflow-testnet.lnk`). The Claude app kills processes started from its own sessions, so do not start it from a Claude session.
3. Watch it:
   - `logs\bot-testnet.log`;
   - `python -m lbot.ctl --to testnet status`;
   - stop it with a file named `STOP` in the bot folder (it cancels every order first).

TxFlow has **no order expiry on perps and no dead-man switch**. If the bot or the PC dies, its quotes stay on the book until:
- the supervisor restarts the bot, which cancels leftovers at startup; or
- you cancel them in the TxFlow app.

On mainnet, check the app after any crash.

## 6. Mainnet (later; the bot refuses until every line is true)

1. Written confirmation from TxFlow that Jenson may use TxFlow from where he lives (Terms 1.3, Singapore).
2. Written permission from TxFlow to run this market-making bot (Terms 3.1(l)). Keep the email.
3. An access code and API (`/exchange`) whitelisting: txflow.com/apply.
4. A separate main and agent pair for mainnet, with `TXFLOW_ENV=txflow`, approved with the same tool (it then says REAL MONEY).
5. `config.txflow-live.yaml` with:

```yaml
env: txflow
mode: live
live: true
txflow:
  bot_permission_confirmed: true
  permission_reference: "<who, date, subject of the email>"
```

   Pilot cap: `capital_usd: 500`.
6. Start through `lbot-live` with the `--live` flag. Without the flag, `live: true`, `bot_permission_confirmed` and `permission_reference`, the bot refuses (three separate checks).
