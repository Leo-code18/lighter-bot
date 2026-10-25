# Delta-neutral TxFlow points bot: design note

Date: 25 Oct 2026. Code: `lbot/strategies/delta_neutral.py` (strategy), `lbot/strategies/dn_risk.py` (gate),
`lbot/hyperliquid*.py` (hedge venue), `lbot/dn_app.py` + `python -m lbot.dn` (run), `run_dn.py` (supervisor).
Brief: [HANDOFF-delta-neutral.md](HANDOFF-delta-neutral.md). Tags: **C** = read on an official page or by
my own API read today; **E** = my estimate; **U** = unknown.

## 1. What it does

| Piece | As built |
|---|---|
| TxFlow leg | BTC, ETH, SOL perps. Opens and closes **only with post-only (ALO) maker orders** at the touch, one resting order per market, at most $500 each. Holds the position |
| Hedge leg | Hyperliquid. Every TxFlow fill is hedged by an equal and opposite **IOC** on the next tick (0.5 s); paper shows the pair flat again within about 1 s |
| Direction | Per market, from the funding carry `hedge funding - TxFlow funding` (EMA, 2 h): long TxFlow where TxFlow funding is lower, short where it is higher. Net funding is >= 0 when chosen |
| Flips | Only when the carry has held the other sign 2 h, the position is past its min hold, and the carry pays a close + reopen of both legs within 24 h |
| Size | $3,000 per leg (summed over markets; capped at 95% of 3x each leg's equity). Weights follow the carry, 15-60% per market |
| Turnover | Presets: `hold` (flips only), `daily` (re-weight once a day, min hold 4 h), `active` (every 8 h, min hold 2 h). Config refuses a min hold under 1 hour |
| Basis | TxFlow trades a steady 10-13 bps below Hyperliquid on all three markets (25 Oct, C, own reads; a quote-currency effect). Entries and voluntary exits wait until the basis is within 4 bps of its 1-hour average |
| No points input | Nothing in the code reads points, volume targets or a points formula. It would trade the same with no points program |

## 2. Cost per point (the target metric)

Live inputs, 25 Oct 2026 08:56 UTC (`tools/dn_costmodel.py`, public data only):

| Market | TxFlow funding %/h | HL funding %/h | HL 14-day mean %/h | Carry %/h | Direction | Basis (bps) | TxFlow 24h vol |
|---|---|---|---|---|---|---|---|
| BTC | +0.00085 | +0.00105 | +0.00099 | 0.00020 | long TxFlow | -11.0 | $47.5M |
| ETH | +0.00000 | +0.00125 | +0.00077 | 0.00125 | long TxFlow | -11.8 | $13.3M |
| SOL | -0.00120 | +0.00045 | +0.00062 | 0.00165 | long TxFlow | -13.4 | $3.9M |

TxFlow platform: 24h perp volume **$114M**, open interest **$85M** (C, sum over all 243 perps). One hour later
BTC's carry had flipped to -0.0007 %/h: TxFlow funding moves hourly, so carry is a bonus, not a plan.

Cost per $ of TxFlow volume (one way, both legs): TxFlow maker 1.5 + HL taker 4.5 + HL slippage 0.5 + legging
1.0 = **7.5 bps** (E for the last two; paper measures them).

| Turnover | Round trips / week | TxFlow volume / week | Trading cost / week | Points / week: volume / OI / fees / **blend** | **$ per point**, carry 0 | $ per point at the best live carry |
|---|---|---|---|---|---|---|
| hold | 1 | $6,000 | $4.50 | 9 / 44 / 5 / **19** | **$0.23** | negative (carry $8.30/wk > cost) |
| daily | 7 | $42,000 | $31.50 | 66 / 44 / 33 / **48** | **$0.66** | $0.49 |
| active | 21 | $126,000 | $94.50 | 197 / 44 / 98 / **113** | **$0.83** | $0.76 |

How points are estimated (E): TxFlow shares 1,250,000 points a week and keeps the formula secret (C). Each
column is our share if points went by that factor alone: volume (our / platform volume), OI ($3k held / $85M),
fees (ours / platform volume x 3 bps). Blend = their average. Not modelled: TxFlow says scoring limits the
largest traders (would raise our share), and flagged farming earns 0. No points-per-dollar data has been
published for the 20 Oct drop (U, research agent 25 Oct).

| Reading | |
|---|---|
| Cheapest per point | `hold`, if open interest counts: OI points are free and the carry can pay the fees. Risk: "a minimum amount of genuine trading in an epoch to qualify" (C), threshold unpublished |
| Recommended start | `daily` on the $500 pilot: real volume every day from carry re-weighting, about $0.66 a point before carry |
| Most points | `active`: 2.4x the points of `daily` for 3x the cost |
| Worst case | $31.50 a week at `daily` with 0 points if TxFlow treats the pair as farming |

Pilot scale ($500 total = $250 per venue, $750 per leg): costs and points both scale by 1/4.

## 3. TxFlow's rules and how the bot stays inside them

| Rule (source) | How |
|---|---|
| No wash trading / self-matching, incl. "accounts you control" (Points Terms 3.1) | One TxFlow account. One resting order per market, so the bot's own orders cannot meet. Every IOC is checked against our own resting orders (gate: `self-cross`). The pair bot refuses to start in testnet/live while the market maker's bot holds its testnet/live mutex (two bots, one account) |
| No Sybil, one account and wallet per venue (3.1) | One account per venue in `.env`; no sub-accounts |
| No "cycling trades with no genuine market intent" (3.1) | Min hold of hours (config refuses < 1 h). Every trade has a carry reason (entry, carry flip that pays, carry re-weighting). No close-and-reopen of an unchanged position, no timer churn |
| "Having another trading purpose alongside farming does not change the assessment" (3.2) | Read as a warning: the carry trade is genuine, but TxFlow alone decides. The design keeps every trade explainable by carry; nothing guarantees points |
| Bots need written, express permission (Terms of Use 3.1(l)) | Live refuses unless `txflow.bot_permission_confirmed: true` AND `txflow.permission_reference` says where the permission is |
| No VPNs or proxies (Terms of Use 1.4) | The bot connects directly; no proxy setting exists |
| Orders cancelled before filling earn nothing (How Points Work) | The bot does not rely on resting orders for points |

## 4. Hedge venue: Hyperliquid terms (Jenson decides)

Read by me in the app, 25 Oct 2026 (C): https://app.hyperliquid.xyz/terms, "Last updated on June 15, 2026".

| Clause | What it says |
|---|---|
| 1.6 Restricted Persons | (a) people who "reside in, are located in", are incorporated in or have a registered office in the US or Ontario; (b) the same tests for jurisdictions under sanctions or export controls ("Restricted Territories"); (c) citizens of Restricted Territories, wherever they are. No list of sanctioned places is given |
| Singapore, Indonesia | Not named anywhere in the Terms |
| 3.1.5 | No VPNs or proxies to conceal location; no false statements about residency or citizenship |
| 3.1.8 | Bots are banned only when they exceed reasonable usage, bypass rate limits or disrupt the system |
| 6.1 | The Company's eligibility decisions are final |
| Context (R) | MAS put Hyperliquid on its Investor Alert List on 26 Jun 2026 ("not a ban" per Hyperliquid) |

Fees (C, docs): 0.015% maker / 0.045% taker at the base tier. Minimum order $10. Agent (API) wallets sign
trades only. Testnet faucet needs a mainnet deposit from the same address.

## 5. Risks and what the code does

| Risk | Handling (config key) |
|---|---|
| Legging: TxFlow fills, the hedge fails or slips | Hedge IOC within 8 bps of the HL touch. Naked above $15 for 10 s, or a 25 bps adverse move: reduce-only IOC on the naked leg, then no entries for 5 min (`dn.legging`) |
| A hedge send times out | Every Hyperliquid order carries `expiresAfter` = send + 5 s; the outcome is settled by `orderStatus` after that; no new hedge in that market until then |
| Either leg liquidated on its own (separate margin) | Alert below 18% to liquidation; no entries below 12%; below 8% the market is halved on both legs (`dn.liq`). Moving collateral is Jenson's job |
| Venue outage or stale data | Feed silent 5 s or account data 90 s old: that venue is down. No TxFlow orders at all while the hedge venue is down (a fill could not be hedged). One venue down 60 min: flatten the reachable leg and pause (`dn.outage.flatten_after_min`; 0 = never; see section 8) |
| Funding flips | Re-read every 60 s; direction changes only when it pays after costs (section 1) |
| Pair loss | Combined equity of both legs down $40 since 00:00 UTC (2% of $2k): cancel, flatten both legs pairwise, halt until 00:00 UTC (`risk.daily_loss_usd`; per-leg P&L is not a loss signal in a hedged pair) |
| Basis jumps | Entries wait for the basis to return within 4 bps of its average |
| Laptop sleeps / Claude app restarts | Idle sleep blocked while running (lbot/awake.py); start through Explorer (`dn-*.lnk`); supervisor restarts a dead or silent bot. A VPS is better for unattended live running |
| Keys leak into logs | Keys read from `.env` only, never os.environ; both registered with the log/journal filter; the static key-touch test covers the new files |

## 6. Who does what

| Role | Does | Never |
|---|---|---|
| Script (`python -m lbot.dn`) | Every order, hedge, cancel and check, in milliseconds, through `LegRisk.approve` | Waits on an LLM |
| Sonnet monitor (hourly, `docs/delta-neutral-monitor.md`) | Reads `tools/dn_status.py`: data sanity vs reference venues, venue health, fees, carry, holding times, cycling, one account. Writes one status line, alerts Jenson | Places, cancels or sizes orders; edits config or code |
| Opus orchestrator (daily or on alert) | Reviews metrics, proposes bounded config diffs with reasons, runs build/audit lanes | Applies a live change without Jenson's OK |
| Jenson | Accounts, keys, `.env`, collateral moves, starts/stops live, approves diffs | |

## 7. Commands

| Want | Do |
|---|---|
| Check config and gate | `.venv\Scripts\python.exe -m lbot.dn check` |
| Paper run | `.venv\Scripts\python.exe tools\make_dn_shortcuts.py --paper-hours 24`, then `explorer.exe dn-paper.lnk` |
| Status / positions / plan / ledger | `.venv\Scripts\python.exe -m lbot.ctl --to dn-paper status` (`pos`, `orders`, `plan`, `ledger`, `risk`) |
| Pause (keep hedged positions) / orderly exit / urgent exit | `kill`, `exit`, `flatten`; `resume` |
| Hard stop | Create `STOP` in the bot folder: cancels every resting order on both venues, flattens nothing, logs what stays open |
| Report | `.venv\Scripts\python.exe -m lbot.dn report logs\dn-paper` |

## 8. Choices worth a second look

| Choice | Why | Alternative |
|---|---|---|
| Taker hedge (4.5 bps) | No leg risk beyond about 1 s | Maker hedge (1.5 bps) would cut 40% of the cost but leaves the pair naked until it fills |
| Flatten the reachable leg after 60 min of outage | The handoff asks for it | It turns a hedged pair into a naked one; if the dead venue returns at a different price, that is a loss. Holding is better unless the venue is gone for good. Set 0 to never flatten |
| `STOP` blocks hedges too | STOP means "send nothing" everywhere in lbot | A fill caught mid-hedge stays naked under STOP (logged loudly every 30 s); `kill` instead keeps hedging |

## 9. Paper results

Filled in from the 24 h paper runs (`logs/dn-paper-daily`, `logs/dn-paper-active`): see `docs/delta-neutral-report.md`.
