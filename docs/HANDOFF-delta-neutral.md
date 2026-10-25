# Handoff: delta-neutral points bot (TxFlow leg + hedge leg)

Written 25 Oct 2026 by the orchestrating session. Self-contained: read this, then docs/lighter-brief.md,
docs/design.md and the TxFlow docs (https://docs.txflow.com/llms.txt, full text at /llms-full.txt).

## Goal
Earn TxFlow Season 1 points (started 12 Oct 2026, ends Q1 2027 at the latest) with near-zero price exposure:
hold real positions on TxFlow, hedge them 1:1 on a second venue, and make the carry and fees as cheap as possible.
Real money: US$2,000 total. Jenson's facts: Indonesian passport + KTP, studying in Singapore.
TxFlow support told him he is eligible.

## The model
| Piece | Rule |
|---|---|
| TxFlow leg | Open positions in BTC/ETH/SOL perps with **post-only maker orders** (1.5 bps at VIP0) and **hold them**. Open interest, activity over time, fees paid and TVL all feed points. |
| Hedge leg | Equal and opposite size on the hedge venue (candidate: Hyperliquid, 1.5 / 4.5 bps), placed as soon as the TxFlow fill lands, so net delta stays about 0 |
| Direction | Pick long or short on TxFlow so **net funding is >= 0**, e.g. long where TxFlow funding < hedge funding. That makes it a real funding-carry trade with genuine market intent, not a points-only trade |
| Turnover | Rotate or rebalance on a schedule (e.g. daily, or when funding flips), with a **minimum holding time of hours, never seconds**. Volume comes from real entries, exits and rebalances |
| Size | About $1k collateral per venue, leverage <= 3x, so notional <= ~$3k per leg |
| Measure | Points per week (TxFlow info API), and cost per week (fees + funding + slippage + hedge legging). The target metric is **cost per point** |

## Hard rules (from TxFlow's own terms; break one and points are cut retroactively)
- No wash trading or self-matching: "trading with yourself or with accounts you control to inflate trading metrics" (Points Program Terms §3.1).
- One account and one wallet per venue: "creating or operating multiple accounts or wallets… to farm Points" is banned.
- No cycling: "Artificial volume: cycling trades with no genuine market intent" is banned. So no open-and-close loops.
- "Activity that only exists to collect Points earns fewer Points or none". The carry and hedge logic is what keeps it genuine.
- Terms of Use §3.1(l): bots need TxFlow's **written and express permission**. Live mode stays locked behind config flag
  `txflow.bot_permission_confirmed: true` until Jenson has that in writing. §1.4: no VPNs or proxies, ever.
- Hedge venue eligibility is **not verified**. Show Jenson the hedge venue's exact terms (residence vs location wording) and let him
  decide. Don't rule on his eligibility yourself.

## Risks the design must handle
- Legging: the TxFlow fill lands but the hedge fails or slips. Cap the time and the price gap; if exceeded, flatten the naked leg.
- Separate margin: either leg can be liquidated on its own. Keep a liquidation-distance floor on both and alert early.
  Collateral transfers between venues are Jenson's manual job.
- Venue outage or stale data on either side: stop new entries, keep the hedge, and flatten only if one side is unreachable for X minutes.
- Funding flips: re-check every hour (TxFlow funding is hourly). Rotate the direction only when it pays after costs.
- The laptop sleeping or the Claude app restarting freezes or kills the bot. Use lbot's keep-awake and an Explorer-launched supervisor
  (see predictions-cup-bot/run_live.py). A VPS is better for unattended running.

## Where to build
- Repo: C:\Users\JensonRadjawali\Downloads\lighter-bot (package `lbot`). Reuse the core: risk gate, engine, paper mode, supervisor,
  ctl console, keep-awake, secret scrubbing. Don't fork it.
- The session "Lighter bot: market maker, testnet-first build" is adding the **TxFlow exchange adapter** in this repo right now.
  **Coordinate:** you own `lbot/strategies/delta_neutral.py` plus the **hedge-venue adapter**, and you consume its TxFlow adapter.
  Don't edit its files; message that session for adapter changes.
- TxFlow API: no API keys. An agent key is authorised with `approveAgent` (EIP-712 + MessagePack); /exchange allows 10 req/s per IP.
  Testnet rpc.txflow-testnet.xyz, faucet `POST /request-fund`.

## Who does what (the script trades, the agents supervise)
| Role | Does | Never |
|---|---|---|
| **Script (lbot)** | Every order, hedge, cancel and risk check, in milliseconds, deterministically | Waits on an LLM to place an order |
| **Sonnet monitor agents** (scheduled, e.g. hourly) | Data sanity: prices, funding and mappings vs reference venues. Venue health. Points and fees tracking. Compliance check: holding times, no cycling, one account. They write a status line and alert Jenson | Place, cancel or size orders. Edit config or code |
| **Opus orchestrator** (daily, or on an alert) | Reviews the metrics, proposes bounded parameter changes as a config diff with reasons, runs the build and audit lanes | Applies a live change without Jenson's OK |
| **Jenson** | Approves config diffs, holds the keys, starts and stops live, does collateral transfers | — |

Why: LLM calls take seconds while the script reacts in milliseconds. Usage limits can cut an agent off mid-night. And this is real
money: no Claude agent may place or change trades. On 17 Oct a Haiku approver on the Predictions Cup bot was too slow and had to
be switched off.

## Money rules
Build and test only: paper first, then testnet. Never create accounts or wallets, never handle private keys, never place mainnet
orders. Jenson creates the accounts and keys, puts them in .env, and starts live. The pilot is capped at $500.

## Done means
1. A design note with cost-per-point estimates, for 3 turnover settings
2. Paper mode on live public data from both venues: delta, funding P&L, fees, simulated points inputs
3. Testnet run (Jenson supplies testnet keys)
4. Independent Sonnet audit passed: no order without risk checks, no self-cross, legging cap enforced, both live flags plus the
   permission flag required, STOP flattens nothing silently and cancels resting orders, secrets never logged
5. A go-live checklist for a $500 pilot

Report in short tables. Commit at every checkpoint (repo-local identity
277562119+jensonrajawali10@users.noreply.github.com / "Jenson Radjawali").
