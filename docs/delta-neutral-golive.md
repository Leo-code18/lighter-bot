# Pair bot: go-live checklist, $500 pilot (TxFlow + Lighter-RH)

Every box is Jenson's to tick. Claude builds and tests; it never starts live, creates accounts, holds keys or
moves funds. Pilot: $250 on TxFlow, $250 on Lighter-RH, leverage = Jenson's manual setting (default 5x until set),
pair loss stop $10 a day, weekly net-cost budget $2.50 (`config.dn.example.yaml`).

## A. Permissions and eligibility (before anything else)

| # | Item | Done when |
|---|---|---|
| A1 | TxFlow **written** bot permission (Terms of Use 3.1(l)) | You hold the email/ticket; `txflow.bot_permission_confirmed: true` and `txflow.permission_reference: "<where it is>"` in `config.dn.yaml` |
| A2 | TxFlow mainnet API access | Mainnet `/exchange` is whitelisted (txflow.com/apply, access code): confirm in the same thread as A1 |
| A3 | TxFlow eligibility answer kept | TxFlow support's written "eligible" reply saved next to A1 |
| A4 | Lighter-RH clearance kept | Lighter's written answer saved; you have read the RH points terms ("activity primarily intended to farm points", "artificially inflating trading volume", bots "to manipulate Program metrics"; points reversible after the program) |
| A5 | Activity floor decision | `dn.activity.weekly_usd` stays 0 unless you decide a paced floor is acceptable under both venues' terms (design note section 3) |
| A6 | Never a VPN or proxy, on either venue | |

## B. Accounts and keys (Jenson)

| # | Item | Done when |
|---|---|---|
| B1 | One TxFlow account, one Lighter-RH account; no sub-accounts, no second wallet | |
| B2 | Trading keys only, created by you | TxFlow: an approveAgent agent key (cannot withdraw). Lighter-RH: an API key, index 4..254, not 157. `.env` has `TXFLOW_ENV=txflow`, `TXFLOW_ACCOUNT_ADDRESS`, `TXFLOW_AGENT_PRIVATE_KEY`, `LIGHTER_ENV=rh`, `LIGHTER_ACCOUNT_INDEX`, `LIGHTER_API_KEY_INDEX`, `LIGHTER_API_PRIVATE_KEY`, and NO wallet key or seed phrase (the bot refuses to start otherwise) |
| B3 | Lighter withdrawal destination | `dn.hedge_l1_address` = the wallet that owns the Lighter account (an API key can sign a secure withdrawal, which only pays out there; the bot checks it at start) |
| B4 | $250 on each venue (USDC on TxFlow, USDG on Lighter-RH) | Both equities show about $250 in `-m lbot.ctl --to dn-live pos` |
| B5 | Leverage | `dn.leverage` = your manual setting; `-m lbot.dn check` accepts it; start refuses anything above a venue's max (TxFlow 75x/50x SOL, Lighter-RH 50x/25x SOL on 25 Oct) |
| B6 | The market maker (`lbot run`) is NOT running live on the same machine | The pair bot refuses to start while it does |

## C. Evidence before money

| # | Item | Pass mark |
|---|---|---|
| C1 | Offline tests | `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` all green |
| C2 | Independent audit | docs/delta-neutral-audit.md: no open HIGH or MED for the Lighter-RH design |
| C3 | Paper matrix on live data | docs/delta-neutral-report.md: at your leverage, 0 liquidations, trims explained, naked max < 30 s, cost per $ within 1 bp of the 2.65 bps model |
| C4 | Testnet selftest | `python -m lbot.dn selftest` all PASS (docs/delta-neutral-testnet.md) |
| C5 | Testnet pair run, 24 h, incl. the deleverage drill | Same marks as C3 |
| C6 | Drills on testnet | STOP (cancels, keeps positions, stays paused across a restart), `kill`, `resume`, `exit`, `flatten` each behave as documented |

## D. Running it

| # | Item | Done when |
|---|---|---|
| D1 | Machine | A VPS, or the laptop on mains power with the lid open |
| D2 | Start | `config.dn.yaml`: copy the example, set `live: true` + A1 + B3 + B5; `tools\make_dn_shortcuts.py`; `explorer.exe dn-live.lnk` (never from a Claude session) |
| D3 | Monitor | Hourly Sonnet monitor and daily Opus review from docs/delta-neutral-monitor.md; one test alert received |
| D4 | First hour | `status` every 15 min: fills hedged (net ~0), no veto storms, `liq` on both legs above 1.5 x `T`, `req` well under 60/60 |

## E. Stop rules for the pilot

| Trigger | Action |
|---|---|
| A taker deleverage, a forced flatten (legging, outage) | `kill`, read the log, fix before `resume` |
| Pair loss stop hit ($10/day) | The bot flattens and halts itself until `resume`; review first |
| COLLATERAL alert | Move the amount it names, the way it names: `rebase -X` before sending, `rebase +X` once it arrives |
| First Tuesday drop | Points credited vs the week's cost (`ledger`, `tools/dn_weekly.py`); scale only on your decision |
| Either venue says the activity is farming, or points are 0 two weeks running | `exit` and stop |
