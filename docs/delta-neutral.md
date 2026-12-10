# Delta-neutral TxFlow points bot: design note

Date: 25 Oct 2026 (hedge moved to Lighter-RH the same evening). Code: `lbot/strategies/delta_neutral.py`
(strategy), `lbot/strategies/dn_risk.py` (gate), `lbot/strategies/dn_config.py` (config), `lbot/dn_app.py` +
`python -m lbot.dn` (run), `run_dn.py` (supervisor). Hedge adapters: `lbot/lighter_exchange.py` (Lighter, the market
maker's audited adapter) and `lbot/hyperliquid*.py` (fallback, paper/testnet only). Brief:
[HANDOFF-delta-neutral.md](HANDOFF-delta-neutral.md). Tags: **C** = read on an official page or by my own API read;
**E** = my estimate; **U** = unknown.

## 0. Objective and rules (Jenson, 25 Oct)

Stay profitable, or lose as little as possible. TxFlow pays no points for "holding a position on its own" (How
Points Work, C), but open positions count toward the score once you trade, and an epoch needs "a minimum amount of
genuine trading" (threshold unpublished, C). So the bot holds carry-paying positions and trades only for a reason.

| Priority | Rule | Where in the code |
|---|---|---|
| 1. Carry first | Hold a market only while its carry (hedge funding - TxFlow funding, held direction) pays for a maker round trip over `carry.horizon_h` (72 h). Leave only when holding costs more than leaving (`carry.exit_horizon_h`, 24 h), confirmed for 4 h, past the min hold. The carry is a 12 h EMA; an entry needs 6 h of the same sign; a market just left waits 12 h (audit 4, M3: hourly funding is noisy). Nothing pays: nothing is held | `Planner.decide`, `Planner.plan` |
| 2. Maker-only volume | TxFlow entries and exits are post-only. The hedge rests post-only at the Lighter touch and becomes an IOC only after `hedge.maker_wait_s` (15 s), a `hedge.maker_max_adverse_bps` (4 bps) run, a forced flatten, an urgent deleverage or shutdown. IOC hedge notional is capped per UTC day (`hedge.taker_cap_usd_day`; breach: hold-only to midnight) | `_hedge`, `_should_take` |
| 3. Passive quoting | Off. The market maker's paper data says it bleeds | (not built) |
| 4. Downside caps | Weekly net-cost budget (`budget.weekly_cost_usd` $2.50 at $500: fees + legging + deleverage - funding; breach: hold-only to the next epoch). Pair daily loss stop ($10). Per-leg leverage (`dn.leverage`, section 2) with AUTO-DELEVERAGE of both legs. Collateral-imbalance alert (transfers stay manual). Legging cap (30 s / 15 bps) | `_budget`, `_delever_guard`, `_collateral_guard` |
| 5. Weekly scorecard | Net P&L, funding, maker edge, fees, legging, deleverage cost, OI and volume per leg, points, cost per point | `Ledger`, `tools/dn_weekly.py` |
| 6. Every trade has a reason | Each order is journalled with `why`: `carry: SOL:enter->L$712`, `delever x0.80: hedge SOL 2.1% < T 3.0%`, `activity-floor rotate ...`, `risk: legging guard`, `hedge: TxFlow net +0.004 units` | `send(..., why=)` |

## 1. What it does

| Piece | As built |
|---|---|
| TxFlow leg | BTC, ETH, SOL perps. Opens and closes **only with post-only (ALO) maker orders** near the touch, one resting order per market, at most $200 each (`entry.slice_usd`). Holds the position |
| Hedge leg | **Lighter on Robinhood Chain** (`dn.hedge_env: rh`, chain 466324; Lighter cleared Jenson in writing). Standard account: 0 maker / 0 taker fees, 200 ms maker and cancel delay, 300 ms taker delay (env table). Every TxFlow fill is hedged from a separate safety loop (woken by the fill, else every 0.25 s): post-only at the touch first, an IOC only when it must. Both legs earn points (TxFlow Season 1 + Lighter RH points). Hyperliquid (`hl`) remains as a fallback adapter, refused for live (audit 4, M1b) |
| Direction | Per market, the direction that EARNS the carry: long TxFlow where TxFlow funding is lower, short where it is higher. Carry = Lighter funding - TxFlow funding, both hourly, both in %/h (Lighter `market_stats.current_funding_rate`, C) |
| Size | `dn.leverage` x each leg's collateral x 0.95, on the leg with less equity (margin does not net across venues), shared by the qualifying markets by net carry, at most 60% each, and at most `dn.depth.max_frac` (25%) of the thinner side of the Lighter book within 10 bps. A held market counts at the dollars of its plan, i.e. at the price the plan was written at; with `dn.alloc.mark_to_market: true` (default off; on in `config.dn-lighter-hedge.example.yaml`) it counts at the current price, so the cap binds on what the position is worth now. A cut back to the cap is logged and journalled as `scaled to cap` |
| Turnover | Presets: `hold` (flips only), `daily` (re-weight once a day, min hold 4 h), `active` (every 8 h, min hold 2 h). Config refuses a min hold under 1 hour |
| Basis | TxFlow trades a steady ~11-12 bps below Lighter-RH on BTC/ETH/SOL and ~19 on LIT (26 Oct, C), with ~1 bp of noise that reverts within a minute. Entries and voluntary exits wait until the basis is within 4 bps of its 1-hour average; with `entry.basis_k` they wait (at most `basis_max_wait_min`) for k rolling std in the order's favour, which buys about k bps an entry. Not an arbitrage on its own (report section 6) |
| Request budget | Lighter Standard: 60 requests a minute for everything on the account, counted per transaction (`dn.hedge_limits`). Routine sends (maker hedges, reprices, exits) leave a reserve of 15 for urgent ones (IOC hedges, unwinds, cancels), which may wait up to 2 s. A maker hedge reprices only after the touch moved 0.5 bps and 3 s have passed. Holding needs a few requests an hour |

Lighter-RH depth (25 Oct, one minute of books, C): thinner side within 5 bps above $1.1M on BTC and $0.7M on ETH,
above $130k on SOL; spread 0.7-1.1 bps. At pilot size the depth cap never binds.

## 2. Leverage and auto-deleverage

Jenson farmed Lighter points by hand at higher leverage than 2x, so leverage is per leg (`dn.leverage.txflow`,
`dn.leverage.hedge`), up to each venue's max for every configured market, checked at start from the venues' own
data (C, 25 Oct: TxFlow 75x BTC/ETH, 50x SOL; Lighter-RH 50x BTC/ETH, 25x SOL, maintenance 1.2% BTC/ETH, 2.4% SOL).
Default 5x until Jenson's manual setting is in. Config refuses a leverage whose full-size liquidation distance
(1/leverage - maintenance) is under the entry floor (1.5% x 1.5): 20x passes, 40x does not.

| Mechanism | Rule (`dn.deleverage`) |
|---|---|
| Threshold T | 3 x the market's realised 1 h move (high - low of the TxFlow mid over the last 60 min), within [1.5%, 25%]; 3% until 15 minutes of prices are in |
| Trigger | Either leg's liquidation distance below T (each leg on its own; the venue's own distance in live, cross margin in paper) |
| Trim | Every held market, BOTH legs, by one factor r = min over legs of equity / (notional x 1.25 T + maintenance): the smallest cut that puts every leg back at 1.25 T; at least 5%. TxFlow is trimmed and the hedge follows, so no leg is ever left alone |
| Maker first | Trims go out as post-only exits (the basis wait is skipped); hedges stay maker-first |
| Taker if it keeps shrinking | Below 0.6 T, or still below T after 120 s: reduce-only IOCs on TxFlow, IOC hedges |
| Entries | Stop while a trim runs, and wherever the projected distance (either leg, after the order) would fall under 1.5 T |
| Events | Ahead of a scheduled macro event (`lbot/volguard.py` pair advice, the market maker's shared module: 120 min before FOMC/CPI/NFP to the end of its blackout) no new risk above leverage x 0.5, and trims start at T / 0.75. Nothing is closed by the advice itself |
| Costs | Fees and legging of a trim are in the weekly budget; the ledger counts trims, taker trims, their cost, the notional trimmed, and the worst liquidation distance per leg |

**Collateral-imbalance alert** (`dn.collateral`). A held pair moves equity from the losing leg's venue to the
winning one. When one leg's free margin ((equity - gross / leverage) / equity) is under 10% while the other's is over
30%, `status`, the monitor and the log say how much to move and which way: the amount that evens out both legs' free
margin. The bot never moves funds. Moving money: `kill`, `rebase -X` before sending, `rebase +X` once it arrives,
`resume`. Money that leaves an account without `rebase -X` first reads as a loss of that size: past
`risk.daily_loss_usd` the bot flattens both legs and stays flat until `resume`.

Two accounts on one venue (the Lighter + Lighter pairs) are named `primary (<env>)` and `hedge (<env>)` in the alert.
The alert keeps its last reading while a held market has no fresh book (a missing mark made the position read as
worth nothing: paper, 3 Dec 2026).

In paper mode the console's `paper-transfer <USD> to primary|hedge [<minutes>]` rehearses the move on the two
simulated balances: at once, or with `<minutes>` on the way, which wants the same four steps around it. It moves at
most the free margin of the account it leaves, and it is refused on testnet and live: the bot has no code that moves
funds (`tests/test_dn_lighter.py`). Not modelled: what the real route between the two accounts costs, how long it
takes, and whether the venue lets unrealised profit leave an account.

## 3. Activity floor (off by default)

`dn.activity.weekly_usd` (0 = off) paces TxFlow volume evenly over the epoch (Monday-Monday UTC), at most one
$200 slice every 3 h, with carry-backed plan changes only:

| Move | When |
|---|---|
| Rotate | A slice from the held market most over its carry weight to the paying market most under it |
| Grow | A paying market into free room |
| Relaxed entry | Only with `relax_entry_pct_h` > 0 and nothing held: the best carry if it misses a round trip by at most that |

A market that received a slice is not a donor for a day, and the reverse: no cycling. Nothing qualifies: the floor
stays unmet and the journal says so (`activity_short`). Its cost is in the weekly budget, so a budget breach stops
it. Every such order carries the reason `activity-floor ...`. Lighter's RH terms ban "activity primarily intended to
farm points": whether a paced floor is acceptable there is Jenson's call, which is why it ships off and its orders
say plainly what they are.

## 4. Cost per point

One way, both legs, per $ of TxFlow volume, maker-first hedge (E): TxFlow maker 1.5 + 30% of hedges as IOCs x
0.5 bps slippage (Lighter: 0 fees) + legging 1.0 = **2.65 bps** (Hyperliquid was 5.05 bps maker-first, 7.5 taker).
A market qualifies at 72 h when its carry is at least 2 x 2.65 / 72 = 0.00074 %/h. At 22:30 SGT on 25 Oct only SOL
cleared it (carry 0.00078 %/h, +$0.01/day at $712; `tools/dn_costmodel.py --carry-first`).

The 25 Oct cost-per-point table (Hyperliquid hedge, `daily` turnover about $0.66 a point) is in git history
(548a50b); with Lighter's 0/0 fees the same volume costs about a third as much. TxFlow publishes no points formula
(C); points per dollar are measured weekly (`tools/dn_weekly.py`).

## 5. TxFlow's and Lighter's rules and how the bot stays inside them

| Rule (source) | How |
|---|---|
| No wash trading / self-matching, incl. "accounts you control" (TxFlow Points Terms 3.1) | One account per venue. The two legs are on separate venues and books, so they cannot trade with each other; on each venue one resting order per market and a self-cross gate. A self-trade on either venue's tape pauses the bot. The pair bot refuses to start while the market maker's bot holds its testnet/live mutex |
| No "cycling trades with no genuine market intent" (3.1); Lighter RH: no "activity primarily intended to farm points", no "artificially inflating trading volume" | Min hold of hours (config refuses < 1 h). Every trade carries its carry, rebalance or risk reason in the journal. No close-and-reopen of an unchanged position; the activity floor is off unless Jenson turns it on |
| Bots need written permission (TxFlow Terms of Use 3.1(l)) | Live refuses unless `txflow.bot_permission_confirmed: true` AND `txflow.permission_reference` |
| No VPNs or proxies (TxFlow 1.4) | Direct connections only; every websocket opens with proxy=None |
| Keys | The bot holds TRADING keys only and has no code that signs a withdrawal or transfer (tests/test_dn_lighter.py scans lbot/). TxFlow: an approveAgent agent key, which "can only trade" (TxFlow docs, C); the adapter refuses an agent that does not trade for the account, and the app refuses one equal to the account. Lighter: an API key; Lighter has no trade-only scope, and an API key can sign a SECURE withdrawal, which only pays out to the account's own L1 wallet (Lighter API docs, C). So the bot refuses to start unless that wallet is `dn.hedge_l1_address`, and refuses a `.env` holding any wallet key or seed phrase |

## 6. Risks and what the code does

| Risk | Handling (config key) |
|---|---|
| Legging: TxFlow fills, the hedge fails or slips | Maker hedge first; IOC within 5 bps of the Lighter touch, sliced to $300. Naked above max($15, the hedge venue's minimum order: about $17 on Lighter BTC at $80k) for 30 s, or a 15 bps
adverse move: reduce-only IOC on the naked leg (net of a younger hedge IOC in flight; a resting maker hedge is cancelled first, and one stuck 'cancelling' over 3 s is treated as gone), then no entries for 5 min (`dn.legging`). No entries while the Lighter spread is above 6 bps |
| A resting order fills past the plan | A Modify carries a size of its own: when the resting order fills while its Modify travels, the Modify rests its full size again and up to old size + new size can fill. The bot modifies only while both together stay inside what is left of the plan; otherwise (the last slices) it cancels and places again (11 Dec: the last slice of an entry filled 87% past the plan in a paper run) |
| The hedge leg cannot take a hedge | The gate refuses a hedge that would take the hedge leg past its inventory cap (1.05 x the plan), its leverage or its liquidation floor. Waiting does not cure that, so the legging guard cuts the excess on the other leg on the next tick (a reduce-only IOC, then the 5 min cooldown) instead of after 30 s; the `leg_flatten` record says why. A refusal that can pass (slippage, no book) still waits for the timer |
| A hedge send's outcome is unknown | Lighter: the order stays pending and the nonce is re-read; the account websocket and a REST reconcile settle it; a maker hedge the adapter still tracks counts as resting. Stuck cancels are re-sent on both venues |
| Either leg near liquidation | Section 2 (auto-deleverage), collateral alert |
| Out of Lighter request budget | Routine sends wait; urgent sends use the reserve; a 429 blocks the whole budget for the venue's cooldown and counts toward the rate halt |
| The bot hangs or crashes with orders resting | A loop that fails 5 ticks in a row cancels everything and exits; the supervisor restarts a bot silent for 2 min; every start cancels orphans on both venues; shutdown hedges with IOCs and cancels anything left (audit 4, M2) |
| Venue outage or stale data | Feed silent 5 s or account data 90 s old: that venue is down. No TxFlow orders while the hedge venue is down. One venue down 60 min: flatten the reachable leg and pause (`dn.outage.flatten_after_min`; 0 = never) |
| Pair loss | Combined equity of both legs down $10 since 00:00 UTC: cancel, flatten pairwise, stay flat until `resume` |
| STOP | Cancels every resting order on both venues, flattens nothing, says what stays open, and stays paused until `resume`, also across a restart (audit 4, L4) |
| The computer sleeps (lid closed) | Testnet and live: on waking, the watchdog sees the safety loop silent and stops the bot, and the supervisor restarts it, so it re-reads the venues. Paper: both loops were silent for the same time, so the process stood still; the bot cancels what rests, writes a `frozen` journal record and carries on (11 Dec) |
| A paper run is restarted | Default: two new accounts at their opening balances. With `paper.resume: true` the simulated accounts, the plan, the day's loss baseline and the run's end time are saved in `state/` and a restart continues from them, until the end time; `run --fresh` starts over. A restart from the supervisor gets the hours that are left |
| Keys leak into logs | Keys read from `.env` only; registered with the log/journal filter; static tests |

## 7. Who does what

| Role | Does | Never |
|---|---|---|
| Script (`python -m lbot.dn`) | Every order, hedge, trim, cancel and check, through `LegRisk.approve` | Waits on an LLM; moves funds |
| Sonnet monitor (hourly, `docs/delta-neutral-monitor.md`) | Reads `tools/dn_status.py`: data sanity, venue health, trims, collateral alerts, budget waits, cycling, one account | Places, cancels or sizes orders; edits config or code |
| Opus orchestrator | Reviews metrics, proposes bounded config diffs with reasons | Applies a live change without Jenson's OK |
| Jenson | Accounts, keys, `.env`, collateral moves between venues, starts/stops live, approves diffs, decides on the activity floor | |

## 8. Commands

| Want | Do |
|---|---|
| Check config and gate | `.venv\Scripts\python.exe -m lbot.dn --config config.dn.yaml check` |
| Paper run | `.venv\Scripts\python.exe tools\make_dn_shortcuts.py --paper-hours 72 --paper-config config.dn-rh-10x.yaml`, then `explorer.exe dn-paper-rh-10x.lnk` |
| Status / positions / plan / ledger | `.venv\Scripts\python.exe -m lbot.ctl --to dn-paper-rh-10x status` (`pos`, `orders`, `plan`, `ledger`, `risk`, `tuning`) |
| Carry record | `.venv\Scripts\python.exe tools\dn_carry.py logs\bot-dn-paper-rh-10x.log --config config.dn-rh-10x.yaml` |
| Live carry vs cost | `.venv\Scripts\python.exe tools\dn_costmodel.py --carry-first` |
| Pause / orderly exit / urgent exit | `kill`, `exit`, `flatten`; `resume` |
| Hard stop | Create `STOP` in the bot folder |

## 9. Paper results

`docs/delta-neutral-report.md` (the 5x / 10x / 20x matrix on TxFlow + Lighter-RH, restarted 00:54 SGT 26 Oct on 2ff3dc4).

## 10. Self-improvement: three loops

| Loop | Who | Cadence | Objective | Can change | Never changes |
|---|---|---|---|---|---|
| 1. Cost self-tuning (`lbot/strategies/dn_tuning.py`) | The script | Evaluates every 60 s; moves only after enough hedged fills | Cost per $ of TxFlow volume, per market cost per $ held | The four knobs below, inside their bounds | Risk limits, leverage, sizes, weights, holding floors, cadence, carry rules, markets, legging tolerance, deleverage rules, live/permission flags, accounts |
| 2. Points tuning (`tools/dn_weekly.py`) | Opus proposes, Jenson approves | Weekly, after each Tuesday credit | Cost per point | A config diff (holding time, turnover, notional, leverage, activity floor) | Anything without Jenson's approval |
| 3. Compliance guard (`tools/dn_status.py`) | Hourly Sonnet monitor (read-only) | Hourly | Holding times, cycling, self-cross attempts, self-trades, ghost hedges, trims, collateral, one account | Nothing: it writes a status line and alerts Jenson | Orders, config, code |

### Loop 1 knobs and bounds

| Knob | Default | Min | Max | Step | Rule |
|---|---|---|---|---|---|
| `entry.offset_ticks` | -1 | -1 | 3 | 1 tick | Damped hill-climb on >= 30 fresh hedged fills; keep a step only if cheaper by more than max(0.3 bps, 2 x SE) |
| `hedge.slip_bps` | 5 | 3 | 15 | 1 bps per evaluation | Calibrated: 2 x p95 adverse IOC hedge slippage + 1 bps (maker fills are not samples), >= 20 hedges |
| `legging.max_s` | 30 | 5 (maker-first: `maker_wait_s` + 5) | config value (tighten only) | 1 s per evaluation | Calibrated: 4 x p95 time from TxFlow fill to hedged, >= 20 hedges |
| Market cost rate | 0 | 0 | 0.01 %/h | measured | (fees + legging) / ($ held x hours) over 72 h; weight only moves from expensive to cheap markets |

Every change is journaled (`tune`), shown by `tuning`, persisted per account, undone by `revert-tuning`. Tuning is
OFF until a paper A/B shows lower cost per $ with no worse safety.
