# Testnet setup (Jenson does this; the bot never creates accounts or keys)

Goal: a Lighter **testnet** account, one API key, and a `.env` file. Testnet money is fake. Do it in
the order below. Anything marked **CHECK ON SCREEN** I could not read from the docs: the testnet app
did not render for my research agent, so those steps come from the Lighter docs, the official
`lighter-python` README and a third-party guide (Hummingbot), and may differ slightly on your screen.

**Never paste the API private key into a chat, a ticket or a screenshot.** It goes into `.env` only.

## 0. What you need

| Item | Detail |
|---|---|
| Browser wallet | MetaMask or similar. For the live account use a wallet you control and keep only what you need on it. A fresh wallet for this bot is cleaner than your main one. |
| This folder | `C:\Users\JensonRadjawali\Downloads\lighter-bot`, with `.venv` already built |
| 10 minutes | |

## 1. Open the testnet app and connect the wallet

1. Go to **https://testnet.app.lighter.xyz** (URL confirmed in Lighter's "Environments" docs).
2. Click **Connect Wallet** and pick your wallet. **CHECK ON SCREEN:** which network MetaMask must be on
   (Lighter signs with its own message format; if the app asks to switch network, accept the switch it asks for).
3. **Test funds.** The official `lighter-python` README says: *"Go to https://testnet.app.lighter.xyz/ and
   connect a wallet to receive $500"* (reported, one line in a README; the docs site mentions no faucet).
   **CHECK ON SCREEN:** whether the balance appears by itself on connect or after a button
   (look for Deposit / Faucet / Mint / "Get test USDC"). A public read of a dummy address showed 10,000
   test collateral on testnet, so the amount may differ from $500. Any amount is fine.
4. If there is no balance after a minute, ask in Lighter Discord `#support` for "testnet funds"; do not send real money anywhere.

## 2. Find your account index

Your **account index** is a number Lighter assigns on first use. Open this in a browser tab (replace the address
with your wallet's `0x...` address):

```
https://testnet.zklighter.elliot.ai/api/v1/accountsByL1Address?l1_address=0xYOURWALLETADDRESS
```

* Take `sub_accounts[0].index` (the lowest number is the master account). That is `LIGHTER_ACCOUNT_INDEX`.
* An error with code `21100` / "account not found" means the account does not exist yet (step 1 not finished).

## 3. Create the API key (one wallet signature)

1. In the app: **Tools, then API Keys, then Generate API Key** (path reported for mainnet; **CHECK ON SCREEN** on testnet).
2. Pick an **API key index** of **5** (allowed range is 4 to 254; 0 to 3 belong to Lighter's own apps; on Lighter-on-Robinhood 157 is also reserved).
3. Approve the **wallet signature** when asked (this is the one-time `ChangePubKey` registration).
4. The page shows a public key and a **private key once**. Copy the private key straight into `.env` (step 4). It cannot be shown again.
5. Check it registered: open
   `https://testnet.zklighter.elliot.ai/api/v1/apikeys?account_index=YOURINDEX&api_key_index=255`
   and look for index 5 with a public key.

**Which key type:** the normal **full API key**. Do not use a read-only token (cannot trade) or a maker-only
key (Premium only, post-only and cancels only: the bot also sends reduce-only exits and a leverage setting).
A full key can trade, cancel and withdraw **only to your own wallet address**; it cannot send money elsewhere.

## 4. Fill in `.env`

Copy `.env.example` to `.env` (same folder) and set four lines:

```
LIGHTER_ENV=testnet
LIGHTER_ACCOUNT_INDEX=<number from step 2>
LIGHTER_API_KEY_INDEX=5
LIGHTER_API_PRIVATE_KEY=<private key from step 3>
```

`LIGHTER_ENV` tags the credentials with the exchange they belong to. The bot refuses to start if it does not equal
`env:` in `config.yaml`, so testnet keys can never reach the real exchange (and the reverse).
`.env` is git-ignored. Do not email it, do not commit it.

## 5. Point the bot at testnet

Copy `config.example.yaml` to `config.yaml` and set (the example already has these for testnet):

```yaml
mode: testnet
env: testnet        # or rh_testnet for Lighter-on-Robinhood testnet (USDG; see section 8)
live: false
```

## 6. Check, then self-test (2 minutes, no risk)

Open a terminal in the folder and run:

```
.venv\Scripts\python.exe -m lbot check
.venv\Scripts\python.exe -m lbot selftest
```

`selftest` places one minimum-size post-only order 2% away from the market (it cannot fill), then checks against
the exchange itself that: the order rests, modify changes the price, modify's size is the new total size, cancel by
client order index works, a crossing post-only is refused, and (informational) the native cancel-all works.
Expected last line: `selftest: ALL REQUIRED CHECKS PASSED`. If any line says FAIL, stop and send me that output
(it never contains your key).

## 7. Run the testnet bot

Start it the same way as the paper bot, through Explorer so it is not tied to a Claude session:
double-click **`lbot-testnet.lnk`** in the folder (or run `explorer.exe lbot-testnet.lnk`).

| Do this | How |
|---|---|
| See status | `.venv\Scripts\python.exe -m lbot.ctl status` (also: `pos`, `quotes`, `risk`; add `--to testnet` if a paper bot runs too) |
| Pause and cancel everything | `.venv\Scripts\python.exe -m lbot.ctl kill`, then `... resume` |
| Hard stop | create an empty file named `STOP` in the folder (PowerShell: `New-Item STOP`). The bot cancels every order and places nothing until you delete it |
| Logs | `logs\bot-testnet.log`, `logs\testnet\main-YYYYMMDD.jsonl` |

**What a good testnet day looks like** (testnet P&L means nothing; the books are thin and synthetic):

| Check | Pass |
|---|---|
| Both sides rest on BTC, ETH, SOL | `ctl quotes` shows a bid and an ask per market |
| Positions in `ctl pos` match the testnet app | same size, same side |
| `req60` in `ctl status` | stays under about 50 |
| After `ctl kill` | no orders left in the app's open-orders list |
| After a restart | the bot says it cancelled leftover orders; nothing duplicated |
| No `rate-limit` or `Standard trading limit` lines in `logs\bot-testnet.log` | |
| Kill tests by hand: `ctl kill`, a `STOP` file, and killing the python process (the supervisor restarts it; leftovers are cancelled at start) | nothing left resting each time |

**Request budget.** The bot counts every transaction in a batch against the 60/min Standard budget
(`limits.count: tx`). If Lighter counts a whole `sendTxBatch` once, quotes could update several times more
often. To check on testnet: after a day, `logs\bot-testnet.log` should show no `rate-limit` lines; then set
`limits: {count: request}` in config.yaml for a few hours and see whether 429 answers appear. Tell me the result.

Error code **52002** ("You've reached the limit of Standard trading ... can now only close or reduce positions")
exists in Lighter's error list and is unexplained in the docs. If testnet shows it, the bot halts new quotes and
only reduces. Tell me; it matters for the live plan.

## 8. Lighter on Robinhood Chain testnet (optional, where the points program lives)

The points program is on **Lighter on Robinhood Chain**, a separate exchange (own accounts, keys, market ids, USDG collateral).
Its testnet API is `https://api.rh-testnet.lighter.xyz` (chain id 300, same as the other testnet, which is why the bot
checks market ids too). To use it: `env: rh_testnet` and `LIGHTER_ENV=rh_testnet`, with an account and API key created
**on that exchange**. **CHECK ON SCREEN:** I could not find a labelled web app or faucet for RH testnet
(Robinhood's docs list `https://robinhoodchain.lighter.xyz` as "Public UI" without saying mainnet or testnet).
If you cannot find RH testnet funds, stay on plain `testnet`; the code path is identical.

## 9. Things only you can confirm (please note the answers)

1. Which network MetaMask is on for the testnet app.
2. Whether test funds arrive automatically on connect, and how much.
3. Whether Tools, API Keys exists on testnet exactly as in step 3.
4. Whether the testnet app shows a Premium/Standard switch (the bot is built and sized for **Standard**: 60 requests per minute).
5. Whether an RH testnet app and test USDG exist.
