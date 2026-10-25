# Pair bot: go-live checklist, $500 pilot

Every box is Jenson's to tick. Claude builds and tests; it never starts live, creates accounts or touches keys.
Pilot size: $250 USDC on each venue, $600 per leg (2.4x), pair loss stop $10 a day (`config.dn.example.yaml`).

## A. Permissions and eligibility (before anything else)

| # | Item | Done when |
|---|---|---|
| A1 | TxFlow **written** bot permission (Terms of Use 3.1(l)) | You hold the email/ticket; `txflow.bot_permission_confirmed: true` and `txflow.permission_reference: "<where it is>"` in `config.dn.yaml` |
| A2 | TxFlow mainnet API access | The market-maker build reports that mainnet `/exchange` is whitelisted (txflow.com/apply, access code). Not verified here: confirm with TxFlow in the same thread as A1 |
| A3 | TxFlow eligibility answer kept | TxFlow support's written "eligible" reply is saved next to A1 (the Terms of Use list restricted regions; keep the reply that covers you) |
| A4 | Hyperliquid terms decision | You have read section 1.6 ("reside in, are located in", US/Ontario/sanctioned places, and citizens of sanctioned places) and 3.1.5 (no VPN); your decision is written down. See docs/delta-neutral.md section 4 |
| A5 | Never a VPN or proxy, on either venue | Both venues' terms forbid it |

## B. Accounts and keys (Jenson)

| # | Item | Done when |
|---|---|---|
| B1 | One TxFlow account, one Hyperliquid account; no sub-accounts, no second wallet | |
| B2 | Agent (API) keys created by you in each venue's app, approved for trading only; Hyperliquid agent "valid until" set | `.env` has `TXFLOW_ENV=txflow`, `TXFLOW_ACCOUNT_ADDRESS`, `TXFLOW_AGENT_PRIVATE_KEY`, `HL_ENV=hl`, `HL_ACCOUNT_ADDRESS`, `HL_AGENT_PRIVATE_KEY` |
| B3 | $250 USDC deposited on each venue | Both equities show about $250 in `-m lbot.ctl --to dn-live pos` after start |
| B4 | The market maker (`lbot run`) is NOT running live on the same TxFlow account | The pair bot refuses to start while it does |

## C. Evidence before money

| # | Item | Pass mark |
|---|---|---|
| C1 | Offline tests | `.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` all green |
| C2 | Independent audit | docs/delta-neutral-audit.md: no open HIGH or MED (M6 needs the market maker's mutex check) |
| C2b | Self-tuning decision | Paper A/B (design note section 10): turn `dn.tuning.enabled` on only if the tuned bot was cheaper and no less safe; otherwise leave it off |
| C3 | Paper, 24 h on live data | docs/delta-neutral-report.md: naked max < 10 s, 0 unexplained forced flattens, measured cost per $ within 2 bps of the 7.5 bps model |
| C4 | Testnet selftest | `python -m lbot.dn selftest` all PASS (docs/delta-neutral-testnet.md) |
| C5 | Testnet pair run, 24 h | Same marks as C3; plus the TxFlow adapter's own selftest PASS |
| C6 | Drills on testnet | STOP (cancels, keeps positions, logs open positions), `kill`, `resume`, `exit`, `flatten` each behave as documented |

## D. Running it

| # | Item | Done when |
|---|---|---|
| D1 | Machine | A VPS, or the laptop on mains power with the lid open (the bot blocks idle sleep; a closed lid still sleeps) |
| D2 | Start | `config.dn.yaml`: copy the example, set `live: true` + A1; `tools\make_dn_shortcuts.py`; `explorer.exe dn-live.lnk` (never from a Claude session) |
| D3 | Monitor | Hourly Sonnet monitor and daily Opus review scheduled from docs/delta-neutral-monitor.md; one test alert received |
| D4 | First hour | `status` every 15 min: each fill hedged (net ~0), no veto storms, liquidation distance > 25% both legs |

## E. Stop rules for the pilot

| Trigger | Action |
|---|---|
| Any forced flatten (legging, outage, liquidation) | `kill`, read the log, fix before `resume` |
| Pair loss stop hit ($10/day) | The bot flattens and halts itself until 00:00 UTC; review before the next day |
| Liquidation distance < 18% on either leg (alert) | Move collateral to that venue (`kill`, transfer, `rebase <amount>`, `resume`) |
| First Tuesday drop | Compare TxFlow points credited vs the week's cost (`ledger`, `report`): actual $ per point vs the $0.66 estimate. Scale up only on Jenson's decision |
| TxFlow says the activity is farming, or points are 0 two weeks running | `exit` and stop |
