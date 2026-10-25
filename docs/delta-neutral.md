# Delta-neutral TxFlow points bot: design note

Date: 25 Oct 2026. Code: `lbot/strategies/delta_neutral.py` (strategy), `lbot/strategies/dn_risk.py` (gate),
`lbot/hyperliquid*.py` (hedge venue), `lbot/dn_app.py` + `python -m lbot.dn` (run), `run_dn.py` (supervisor).
Brief: [HANDOFF-delta-neutral.md](HANDOFF-delta-neutral.md). Tags: **C** = read on an official page or by
my own API read today; **E** = my estimate; **U** = unknown.

## 0. Objective (Jenson, 25 Oct): stay profitable, or lose as little as possible

Volume is one points input among several; the market maker's paper run lost $3-17 a day (docs/report.md), so this
bot earns its points from HOLDING (open interest, TVL) and only trades when the trade pays for itself.

| Priority | Rule | Where in the code |
|---|---|---|
| 1. Carry first | Hold a market only while its carry (hedge funding - TxFlow funding, held direction) pays for a maker round trip over `carry.horizon_h` (72 h). Leave only when holding costs more than leaving (`carry.exit_horizon_h`, 24 h), confirmed for 2 h, past the min hold. Nothing pays: nothing is held | `Planner.decide`, `Planner.plan` |
| 2. Maker-only volume | TxFlow entries and exits are post-only. The hedge rests post-only at the Hyperliquid touch and becomes an IOC only after `hedge.maker_wait_s` (15 s) or a `hedge.maker_max_adverse_bps` (4 bps) run, or in a forced flatten. IOC hedge notional is capped per UTC day (`hedge.taker_cap_usd_day`; breach: hold-only to midnight). Sizes only grow into free room; no re-weighting churn | `_hedge`, `_should_take`, `Planner.plan` |
| 3. Passive quoting | Off. The paper data says it bleeds, and no taker-free hedge removes the inventory drift | (not built) |
| 4. Downside caps | Weekly net-cost budget `budget.weekly_cost_usd` ($10 at $2k: fees + legging - funding; breach: hold-only to the next epoch). Pair daily loss stop ($40). Leverage 2x. Collateral $700 TxFlow / $1,300 Hyperliquid (TxFlow is new: only the margin it needs). Liquidation floors on both legs. Legging cap (30 s / 15 bps) | `_budget`, `_set_hold_only`, `dn_config` |
| 5. Weekly scorecard | Net P&L (pair equity change), funding, maker edge, fees, legging, points, cost per point | `Ledger`, `tools/dn_weekly.py` |

Is anything net-positive before points? `tools/dn_costmodel.py --carry-first` answers it from live funding. At
14:18 UTC on 25 Oct: **no** (BTC -$0.18/day, ETH -$0.26, SOL -$0.04 at $780 a market; SOL needs 84 h of holding to
pay its round trip vs the 72 h horizon). Earlier the same day SOL's carry (0.0016-0.0023 %/h) qualified. TxFlow
publishes no funding history, so the paper runs record how often a market qualifies: `tools/dn_carry.py
logs/bot-<channel>.log` prints, per market and holding horizon, the share of time the carry cleared the bar and
its longest one-direction run.

## 1. What it does

| Piece | As built |
|---|---|
| TxFlow leg | BTC, ETH, SOL perps. Opens and closes **only with post-only (ALO) maker orders** near the touch (`entry.offset_ticks`: one tick inside the spread when there is room), one resting order per market, at most $300 each. Holds the position |
| Hedge leg | Hyperliquid. Every TxFlow fill is hedged from a separate safety loop (woken by the fill, else every 0.25 s): a post-only order at the touch first, an IOC only when it must (section 0) |
| Direction | Per market, the direction that EARNS the carry: long TxFlow where TxFlow funding is lower, short where it is higher |
| Entries and exits | Section 0, priority 1: only when the carry pays for the round trip; out when holding costs more than leaving |
| Size | Up to $1,300 per leg (capped at 95% of 2x each leg's own equity: the $700 TxFlow leg binds), shared by the qualifying markets by net carry, at most 60% each |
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
| Legging: TxFlow fills, the hedge fails or slips | Hedge IOC within 8 bps of the HL touch, sliced to $750. Naked above $15 for 10 s, or a 25 bps adverse move: reduce-only IOC on the naked leg (priced from the mid; our own blocking order is cancelled first), then no entries for 5 min (`dn.legging`). No entries while the HL spread is above 6 bps |
| A hedge send times out | Every Hyperliquid order carries `expiresAfter` = send + 5 s; the outcome is settled by `orderStatus` within seconds after that (or, if that call keeps failing, from the venue's position) and the venue's position adopted. The legging guard does not wait for it beyond 15 s, or at all once the price has run 25 bps |
| The bot hangs or crashes with TxFlow orders resting | TxFlow orders have no expiry. A loop that fails 5 ticks in a row cancels everything and exits; the supervisor kills a bot silent for 2 min and restarts it in 5 s; every start cancels orphans on both venues. Residual: up to about 2 min of unwatched resting orders (at most $500 per market) after a hard hang; their fills are hedged after the restart |
| Either leg liquidated on its own (separate margin) | Alert below 18% to liquidation; no entries below 12%; below 8% the market is halved on both legs (`dn.liq`). Moving collateral is Jenson's job |
| Venue outage or stale data | Feed silent 5 s or account data 90 s old: that venue is down. No TxFlow orders at all while the hedge venue is down (a fill could not be hedged). One venue down 60 min: flatten the reachable leg and pause (`dn.outage.flatten_after_min`; 0 = never; see section 8) |
| Funding flips | Re-read every 60 s; direction changes only when it pays after costs (section 1) |
| Pair loss | Combined equity of both legs down $40 since 00:00 UTC (2% of $2k): cancel, flatten both legs pairwise (`risk.flatten_on_loss_halt`), then stay flat until `resume` (`risk.daily_loss_usd`; per-leg P&L is not a loss signal in a hedged pair). Moving money between the venues: `rebase -X` before sending, `rebase +X` when it arrives, or the transfer in transit reads as a loss |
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
| Status / positions / plan / ledger | `.venv\Scripts\python.exe -m lbot.ctl --to dn-paper status` (`pos`, `orders`, `plan`, `ledger`, `risk`, `tuning`) |
| Undo the self-tuning | `.venv\Scripts\python.exe -m lbot.ctl --to dn-live revert-tuning` (every tuned knob back to its config value, journaled) |
| Pause (keep hedged positions) / orderly exit / urgent exit | `kill`, `exit`, `flatten`; `resume` |
| Hard stop | Create `STOP` in the bot folder: cancels every resting order on both venues, flattens nothing, logs what stays open |
| Report | `.venv\Scripts\python.exe -m lbot.dn report logs\dn-paper` |

## 8. Choices worth a second look

| Choice | Why | Alternative |
|---|---|---|
| Taker hedge (4.5 bps) | No leg risk beyond about 1 s | Maker hedge (1.5 bps) would cut 40% of the cost but leaves the pair naked until it fills |
| Flatten the reachable leg after 60 min of outage | The handoff asks for it | It turns a hedged pair into a naked one; if the dead venue returns at a different price, that is a loss. Holding is better unless the venue is gone for good. Set 0 to never flatten |
| `STOP` blocks hedges too | STOP means "send nothing" everywhere in lbot | A fill caught mid-hedge stays naked under STOP (logged loudly every 30 s); `kill` instead keeps hedging |
| Self-tuning OFF by default | The orchestrator's rule: A/B on paper before trusting it | Turn on with `dn.tuning.enabled: true` once the A/B (section 10) shows lower cost per $ |

## 9. Paper results

Filled in from the 24 h paper runs: see `docs/delta-neutral-report.md`.

## 10. Self-improvement: three loops

| Loop | Who | Cadence | Objective | Can change | Never changes |
|---|---|---|---|---|---|
| 1. Cost self-tuning (`lbot/strategies/dn_tuning.py`) | The script | Evaluates every 60 s; moves only after enough hedged fills | Cost per $ of TxFlow volume (TxFlow fee + Hyperliquid fee + legging vs the basis EMA), from every hedged fill; trading cost per $ held per hour, per market | The four knobs below, inside their bounds | Risk limits, leverage, notional and size caps, allocation min/max weights, holding-time floors, rebalance cadence, carry/flip rules, market list, legging tolerance, live/permission flags, accounts |
| 2. Points tuning (`tools/dn_weekly.py`) | Opus orchestrator proposes, Jenson approves | Weekly, after each Tuesday credit | Cost per point: the week's ledger cost / points credited (Jenson types the points from the dashboard) | A config diff on holding time, rebalance cadence (`turnover`), OI/volume mix (`notional_usd` vs turnover, `alloc`) | Anything without Jenson's approval. About 20 weekly samples are left in Season 1: too few to learn from automatically |
| 3. Compliance guard (`tools/dn_status.py`, docs/delta-neutral-monitor.md) | Hourly Sonnet monitor (read-only) | Hourly | Holding times, cycling (open-to-flat round trips per market per day, reductions within the min hold), self-cross attempts, self-trades, ghost hedges, one account | Nothing: it writes a status line and alerts Jenson | Orders, config, code |

The bot also guards loop 3's rules in code: one resting order per market, the self-cross gate, min hold >= 1 h
(config refuses less), and a self-trade detector on the public TxFlow tape (both sides our account: pause).

### Loop 1 knobs and bounds

| Knob | Default | Min | Max | Step | Rule |
|---|---|---|---|---|---|
| `entry.offset_ticks` (resting distance from the touch) | -1 | -1 | 3 | 1 tick | Damped hill-climb: measure the best arm on >= 30 fresh hedged fills, try one step, keep it only if cheaper by more than max(0.3 bps, 2 x the standard error of the difference); after every failed try, 1.5x more fills next time (cap 120). A try whose median fill wait exceeds 15 min is rejected at once. One tick is only 0.01-0.1 bps on these books, so expect few moves |
| `hedge.slip_bps` (IOC limit past the touch) | 8 | 3 | 15 | 1 bps per evaluation | Calibrated: 2 x p95 adverse hedge slippage + 1 bps, from >= 20 hedges |
| `legging.max_s` (naked time before a forced flatten) | 10 | 5 | config value (tighten only) | 1 s per evaluation | Calibrated: 4 x p95 time from TxFlow fill to hedged, from >= 20 hedges; never above the config value |
| Market cost rate (planner input, per market) | 0 | 0 | 0.01 %/h | measured | (fees + legging) / ($ held x hours) over 72 h in minute buckets, after >= 10 fills and 2,400 $-hours; the planner subtracts each market's rate minus the average of the markets with data, so weight only moves from expensive to cheap markets (still >= 15% each) |

Every change is journaled (`tune`) with its reason, shown by `tuning`, persisted per account, and undone in one
command (`revert-tuning`). The allowlist is enforced in code: `Tuner.set` refuses any other key, and a state file
naming another key is ignored. Saved overrides apply only while tuning is on and only over an unchanged config
value (tests/test_dn_tuning.py).

### A/B before trusting it

Two paper bots on the same live feeds, same config except `dn.tuning.enabled` (`config.dn-ab-fixed.yaml`,
`config.dn-ab-tuned.yaml`, turnover `active` for more fills per day). Compare cost per $ of volume, cost per $
held, hedge delay and forced flattens after >= 24 h (`python -m lbot.dn report`, `tools/dn_points.py`). Tuning
goes live only if the tuned bot is cheaper and no worse on safety.
