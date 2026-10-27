# Pair bot: independent audit 1 (fresh-context Sonnet, read-only, commit a75a729, 25 Oct 2026)

The auditor wrote nine throwaway repros (E1-E9) and checked signing against the official Hyperliquid SDK
(400 random actions, 0 mismatches), funding units against a live read, and price rounding by fuzzing (60,000
cases, 0 violations). Findings condensed; the "Fix" column is the build session's, with the regression test in
`tests/test_dn_audit1.py`. Audit 2 re-verifies.

| # | Sev | Finding (condensed) | Fix |
|---|---|---|---|
| H1 | HIGH | A TxFlow order stuck in `cancelling` was never re-cancelled, so it kept every forced unwind on that market vetoed as self-cross: the legging cap broke | The safety loop submits the adapter's `stuck_cancels()` every tick; an unwind vetoed for self-cross sends `CancelAll(market)` |
| H2 | HIGH | An unknown-outcome hedge settled with any status other than three listed ones stayed "open" forever, so that market could never be hedged again | Only `open`/`triggered` keep an order (never an IOC); any IOC tracked 10 s past its expiry is dropped and the venue's position adopted; the controller ignores an "in-flight" hedge older than `hedge.stale_s` (20 s) and logs it |
| M1 | MED | An exception early in `tick()` repeated every tick, so STOP, hedging and cancels never ran; the "5 errors: pause" flag was never read | Every stage runs on its own (`_stage`); STOP is read first and failing to read it counts as STOP; a loop that fails 5 ticks in a row cancels every resting order and stops the bot for the supervisor to restart |
| M2 | MED | The hedge gate measured slippage from the mid, so every hedge was vetoed once the Hyperliquid spread passed ~4 bps while entries stayed allowed to 25 bps | Hedge slippage is measured from the touch it takes (plus a mid sanity bound); entries and exits stop while the hedge market is wider than `hedge.max_spread_bps` (6) |
| M3 | MED | Hyperliquid bookkeeping: a settled fill was not adopted (double hedge); response fills the stream never confirmed blocked REST adoption forever and never reached the ledger | Positions are adopted from REST when nothing is being sent; WebSocket fills stamped at or before the adopted chain time count for the ledger only; response-only fills are booked to the ledger at adoption; the adapter is unhealthy after a reconnect until a read is adopted |
| M4 | MED | One serial tick: a slow TxFlow send delayed hedges, the legging guard and STOP by up to 10 s per call | Two loops: a safety loop (STOP, hedges, legging, stuck cancels; every 0.25 s and on every fill) and the main loop (planning, TxFlow orders) |
| M5 | MED | TxFlow orders have no expiry, so they outlive a hung or crashed bot; `request_stop` allowed one more tick of new orders | Once stopping, `send` refuses every place/modify; the supervisor kills a pair bot silent for 2 min (was 5) and restarts it after 5 s, and every start cancels orphans on both venues. Residual: up to ~2 min of unwatched resting orders after a hang (risk table) |
| M6 | MED | The pair refused to start next to the market maker, but not the reverse | Asked the market-maker session to check `Global\lbot-dn-<mode>-bot` in its App.build (its file). Open until it lands |
| L1 | LOW | Hedges were not sliced to `max_order_usd` | Sliced |
| L2 | LOW | Unwinds were priced from the touch and vetoed by the unwind-slippage cap in a wide TxFlow spread | Priced from the mid, inside the cap |
| L3 | LOW | The legging flatten used a net read before an await and could fire while a hedge was in flight | Re-read after the await; waits while a hedge is in flight |
| L4 | LOW | `flatten_on_loss_halt` was ignored; after a loss halt the plan re-entered at 00:00 UTC | Honoured; a loss halt sets `exit` (flat until `resume`). Moving money between venues: `rebase -X` before sending, `rebase +X` on arrival (console help) |
| L5 | LOW | `resume` did not clear a leg's rate halt; `kill` and the STOP pause did not survive a restart | `resume` clears both legs' rate halts; pause, exit and disabled markets are persisted in the state file |
| L6 | LOW | With TxFlow down 60 min the bot said "hedge leg flattened" but could only unwind TxFlow | Flatten unwinds every reachable leg; while flattening, hedges may only reduce, so a flattened hedge leg is not re-opened |
| L7 | LOW | `hasattr(ex, "approver")` could skip gate wiring; a failed Hyperliquid orphan cancel was ignored | Testnet/live refuse an adapter without approver/halt_check; an orphan that cannot be cancelled stops the start |
| L8 | LOW | No clock-skew check for `expiresAfter` | Start refuses if the PC clock is > 2.5 s off Hyperliquid's |
| L9 | LOW | Hyperliquid equity marked new fills against a stale mid; a zero perp account value would refuse every hedge silently | Equity marks the positions of the last read; start refuses a zero perp account value with a clear message |
| L10 | LOW | Missing validations | `legging.tolerance_usd >= hedge.min_usd`, `slice_usd >= hedge.min_usd`, max weight x notional <= `max_inventory_usd`, offset and spread bounds |
| L11 | LOW | Live ledger booked no funding; a misread TxFlow position could be mirrored up to the hedge leverage cap | Funding is booked hourly as an estimate in testnet/live (the venue's equity carries the real amount); an opening hedge cannot take the hedge leg past `max_inventory_usd` |

## Invariant verdicts (auditor, on a75a729)

| # | Invariant | Audit 1 | After the fixes |
|---|---|---|---|
| 1 | Nothing reaches a venue without `LegRisk.approve` | VERIFIED (Hyperliquid leverage setting and orphan cancels are not orders) | unchanged |
| 2 | No self-cross | PLAUSIBLE-RISK (M6, H1, unseen Hyperliquid orders) | H1, L7 fixed; M6 waits on the market-maker session; plus a self-trade detector on the TxFlow tape that pauses the bot |
| 3 | Legging cap enforced | VIOLATED (H1, H2, M2, L1, L2) | all five fixed, each with a test |
| 4 | Both live flags + permission + env pairing | VERIFIED | unchanged |
| 5 | STOP | PLAUSIBLE-RISK (M1, M4, L5) | fixed: own loop, read first, fails closed, pause persisted |
| 6 | Secrets | VERIFIED | unchanged |

Tests after the fixes: 68 pair tests (`tests/test_dn_*.py`), 316 in the whole suite, all passing.

---

# Audit 2 (fresh-context Sonnet, read-only, commit 21c15e1, 25 Oct 2026)

Re-verification of audit 1: H1, M1, M2, M4, L1-L11 FIXED; H2, M3, M5 PARTLY (finished below as N1, N4, N6, N10,
N11); M6 fixed by the market-maker session in 1f7abd6 (start-time check). Regression tests: `tests/test_dn_audit2.py`
(the N1 tests were mutation-checked: with the old rule both fail).

| # | Sev | Finding (condensed) | Fix |
|---|---|---|---|
| N1 | HIGH | While a hedge's outcome was unknown, `hedge_busy` stayed true and the legging guard did nothing: a naked TxFlow leg could run 125 bps for 60 s with no flatten | The guard waits for an in-flight hedge only while it is younger than `hedge.stale_s` (15 s) AND the price has not run `legging.max_gap_bps`; the adapter settles unknown outcomes every 1 s and, if `orderStatus` keeps failing past expiry + 10 s, drops the order and adopts the venue's position |
| N2 | MED | A hedge could fire while a TxFlow unwind was in flight (over-hedge, two extra taker legs) | No hedge while an unwind on either leg is in flight |
| N3 | MED | Two unwinds of one leg+market could go out (both loops), and a CancelAll cleared `work` under a newer order | The unwind is reserved before the await; `work` is left for `_execute` to clear |
| N4 | MED | A Hyperliquid read could overwrite a fill that arrived while the read was in flight | A read is adopted only if no fill and no new order arrived after it was requested |
| N5 | MED | Persisted tuning overrides applied even with tuning off or after a config change, and could loosen `legging.max_s` to 15 s; a bad value crashed the start | Overrides load only when tuning is on and the config value is unchanged; bad values are ignored; `legging.max_s` can only tighten |
| N6 | MED | Nothing noticed a stuck safety loop while the main loop kept logging | Heartbeats: the main loop places nothing while the safety loop is > 3 s silent and stops the bot (for a restart) after 60 s |
| N7 | MED | The cost-rate window covered ~2.8 h of holding against 72 h of costs (17x too high, capped), which made the tuned A/B arm equal-weight | Minute buckets; the planner subtracts each market's rate minus the average, so it only shifts weight between markets; tested at the real tick rate |
| N8 | MED | Tuner samples: TxFlow fills carry `cid=0` (no fill-wait measure live); arm taken at fill time; slip sampled from one fill per IOC; one-tick effects are below the noise | Arm and placement time recorded per order; every fill of an IOC sampled; stricter acceptance (2 x SE of the difference), 30-120 samples per step. `cid` on TxFlow fills is the market-maker adapter's (asked) |
| N9 | MED | The epoch ledger reset on every restart | Persisted in the state file with the epoch; restored when the epoch matches |
| N10 | LOW | Shutdown stopped hedging before the cancels landed | `drain()`: after the cancels, keep hedging (only) up to 5 s until no order rests and nothing is naked; hedges and unwinds may go out while closing |
| N11 | LOW | A late stream fill after a response-only adoption was booked twice | Units booked at adoption are netted off later stream fills |
| N12 | LOW | `python -m lbot.dn selftest` did not exist | Added |
| N13 | LOW | websockets 17 uses a system proxy by default (terms forbid proxies) | `proxy=None` on both Hyperliquid sockets; the TxFlow sockets are the market maker's (asked) |
| N14 | LOW | Cooldown and the outage start were lost on restart | Both persisted; the outage clock keeps its start |
| N15 | LOW | dn_status "one account" listed envs only; cycling clock ran from the first open; Hyperliquid precheck ran before the adapter lock; unbounded oid maps | Accounts in the start record and checked; clock from the latest increase; precheck again under the lock; maps pruned. Accepted: reduce-only orders still pass a leg's rate halt (risk-reducing, the adapters back off on 429) |

Also from audit 2: places/modifies of one market on one leg are now sent one batch at a time (per-market lock), so
a forced IOC is approved only after an earlier order of ours is on the adapter's books (self-cross visibility); the
pair takes its own mutex before checking the market maker's (with the market maker checking first, at least one of
two bots starting together sees the other).

---

# Audit 3 (fresh-context Sonnet, read-only, commit 53bc06d, 25 Oct 2026): FAIL, fixed

Audit-2 re-verification: N2-N7, N9-N12, N14, N15 FIXED; N1, N8, N13 PARTLY (N8 and N13 finished by the
market-maker session in 8de23e0: `cid` on TxFlow fills, `proxy=None` on every socket). Invariants 1, 2, 4, 5, 6
VERIFIED; 3 (legging cap) VIOLATED by the findings below. Regression tests: `tests/test_dn_v2.py` (`test_a3_*`).

| # | Sev | Finding | Fix |
|---|---|---|---|
| HIGH-1 | HIGH | Forced buy-side unwinds above ~$750 were always vetoed `max-order-usd` (sized at the mid, checked at the IOC limit) | Sized at the limit price with a 2% margin |
| MED-1 | MED | Naked 15-46 s, not 15 s: each hedge retry restarted the wait; Hyperliquid sends could hold the safety loop 10 s | The legging guard waits on a hedge only while the NAKED age is below `hedge.stale_s`; Hyperliquid send timeout 4 s |
| MED-2 | MED | Hedges waited behind TxFlow stuck-cancel resends | Stuck cancels run last in the safety tick |
| MED-3 | MED | A lost unwind blocked hedging and unwinding indefinitely | Unwinds older than `hedge.stale_s` stop counting as in flight (logged once) |
| L1-L4 | LOW | Tuner state file shapes, stale restored outage start, shutdown cut a send mid-flight, STOP resent CancelAll every tick, measured-zero costs left out of the mean, wall-clock heartbeats | Validated state (bad parts ignored), outage starts older than 2 h ignored, the safety loop finishes its tick (12 s) before stopping and drain ticks are bounded, CancelAll only for orders not already cancelling, `cost_rate` None vs 0, monotonic heartbeats |

The same commit redesigns the strategy for "profitable or least downside" (design note section 0): carry first,
maker-first hedges with a capped IOC fallback, weekly budget, 2x, collateral split. Audit 4 covers it.

---

# Audit 4 (fresh-context Sonnet, read-only, commit 548a50b, 25 Oct 2026): FAIL, fixed

Scope: the "profitable or least downside" redesign on the Hyperliquid hedge (carry-first planner, maker-first
hedges, weekly budget, collateral split). Funding units and the Hyperliquid trade side were checked against live
public reads. Invariants 1, 4, 6 VERIFIED; 2 and 5 PLAUSIBLE-RISK; 3 (legging cap) VIOLATED by H1. Fixes in
3a30330; regression tests `tests/test_dn_lighter.py` (`test_a4_*`). The hedge moved to Lighter-RH in d31a3bd, so
the adapter-side parts of H1 and M1b no longer sit on the live path.

| # | Sev | Finding | Fix |
|---|---|---|---|
| H1 | HIGH | A resting maker hedge stuck "cancelling" (answer lost) blocked both the hedge and the legging guard: naked indefinitely | Controller: a maker hedge still cancelling after `hedge.ghost_s` (3 s) is reported once and treated as gone, so hedging and the guard go on. Stuck cancels are re-sent on both venues. Lighter's adapter drops orders the venue no longer lists. The Hyperliquid adapter's own part (no open-orders reconcile) stays open: Hyperliquid is refused for live |
| M1a | MED | A maker hedge whose send outcome was unknown went untracked; a second hedge could double the hedge | A maker hedge the adapter still tracks is ours (`mhedge`), whatever the send answered |
| M1b | MED | Hyperliquid adapter popped an unknown RESTING order after expiry (only right for IOCs) | Open for that adapter; `check_pair_gate` refuses `hl` for live |
| M2 | MED | Shutdown drain (5 s) shorter than the maker wait (15 s): a resting maker hedge could be left behind | `_should_take` returns "closing" while shutting down (IOC hedges only); a final cancel-all after the drain |
| M3 | MED | The planner churned under noisy carry (sim: up to -$9.5/week at zero mean carry) | `carry.tau_h` 2 -> 12 h, `entry_confirm_h` 1 -> 6 h, `flip_confirm_h` 2 -> 4 h, new `reentry_cooldown_h` 12 h. The paper matrix's carry record (`tools/dn_carry.py`) is the check |
| L1 | LOW | No plan ran while any market lacked funding | Removed; `decide()` already returns no-carry per market |
| L2 | LOW | Pilot entries deadlocked under `rebalance_min_usd` 150 | Default 50 |
| L3 | LOW | Taker cap counted vetoed IOCs | Counted only on an accepted IOC |
| L4 | LOW | STOP pause not persisted until the file disappeared | Persisted on the first STOP tick |
| L5 | LOW | A tiny equity dip scaled every plan down and reset min holds | 5% band; the min-hold clock keeps running |
| L6 | LOW | Legging unwind ignored a younger hedge IOC in flight | Sized net of it |
| L7 | LOW | Maker fills fed the slippage calibration; tuner could set `legging.max_s` under the maker wait | IOC fills only; floor `maker_wait_s` + 5 under maker-first |
| L8 | LOW | `dn_weekly.py` duplicated rows; missing P&L read as free points | Re-runs replace the epoch's row; missing P&L gives no $/point |
| L9 | LOW | Restarts reset the carry EMA and sign clocks | Persisted in the state file; restored if under 2 h old |

The Lighter-RH redesign (hedge venue, per-leg leverage, auto-deleverage, collateral alert, activity floor, request
budget, key checks, pre-event advice) is audit 5's scope.

---

# Audit 5 (fresh-context Sonnet, read-only, commit 3025daf, 26 Oct 2026): FAIL, fixed

Scope: the Lighter-RH redesign. Public reads confirmed Lighter funding units (WS `current_funding_rate` %/h = REST
8 h fraction x 100 / 8), venue limits, and the trim-factor formula (exact cross-margin solution). Invariants 1, 2,
4, 5, 6 VERIFIED; 3 (legging cap incl. trims) PLAUSIBLE-RISK via M1 and L1. Fixes in 1c67afa; regression tests
`tests/test_dn_lighter.py` (`test_a5_*`) run on Lighter-shaped specs (BTC min 0.0002, ETH 0.005, SOL 0.1),
`dn_fixtures.LIGHTER_SPECS`.

| # | Sev | Finding | Fix |
|---|---|---|---|
| M1 | MED | The Lighter adapter re-checks halts before sending and passes only reduce-only orders, so an OPENING hedge was refused under kill or a rate halt (TxFlow naked 30 s, then a taker flatten) | The hedge adapter's `halt_check` is `LegRisk.stop_halt` (STOP only); the gate still vetoes every non-hedge, non-reduce order under any halt |
| M2 | MED | Hedge and unwind sizes ignored the venue's minimum base size (Lighter BTC 0.0002 = $16); a residual between $11 and $16 was retried every tick, eating the request budget | `min_usd(leg, sym)` (hedge.min_usd, min quote, 1.05 x min base); net delta under the hedge venue's minimum is tolerated; unwinds at least one minimum order; a failed hedge send backs off 2, 4 ... 30 s |
| M3 | MED | A 5% trim under the minimum order never executed, so the deleverage never finished and blocked all entries | Each cut is at least one minimum order (rounded up to whole TxFlow steps); a smaller remainder closes the market; "done" when what is left is under a minimum order; a trim that makes no progress for 4 x maker_wait_s is logged and cleared |
| L1 | LOW | An urgent trim with one venue down cut only TxFlow, leaving the hedge leg naked | Taker trims wait while either venue is down (logged every minute) |
| L2 | LOW | recheck_s applied to urgent breaches; a running trim was never deepened | recheck_s waived under 0.6 T; a running trim deepens when a cut 5% bigger is needed |
| L3 | LOW | Stuck cancels ignored 429s and the budget gate ran after the adapter's back-off; a 2 s budget wait could outlive the 2 s approval; nonce re-reads not counted; reprice cancels drew on the urgent reserve | 429 handled; budget checked first; wait 1 s; +1 request when the nonce is dirty; reprice cancels routine |
| L4 | LOW | Wallet-key check by name only; the static no-fund-move test missed SDK names | Also refuses any 64-hex value or 12+ word phrase outside the three trading-key names; the static test matches any call naming withdraw/transfer/shares/stake/pool/margin/integrator/api key/sub-account |
| L5 | LOW | Activity floor skipped the re-entry cooldown; no-cycling memory and reasons lost on restart | Uses the market's real plan; `_act_last` and `why` persisted |
| L6 | LOW | Collateral alert flapped at the threshold | 2-point hysteresis |
| L7 | LOW | Lighter funding stamped at poll time (a dead stats channel never went stale); the event calendar runs out on 10 Dec silently | A stats dict unchanged past funding.stale_s is not re-stamped; daily warning when no event is left |
| L8 | LOW | Entry floor validated with one hedge maintenance rate (SOL is 2.4%); equity <= 0 forced a full unwind on a bad reading; state replace could fail on Windows | Per-market maintenance checked at start; a leg reading equity <= 0 is left out of the trim factor and reported; state replace retried |

---

# Audit 6 (fresh-context Sonnet, read-only, commit e0106fa, 26 Oct 2026): FAIL, fixed

Re-verified audit 5 with its repros: M1, M3, L1, L2, L4, L5, L7, L8 FIXED; M2, L3, L6 PARTLY. Invariants 1, 2, 4, 6
VERIFIED; 3 and 5 PLAUSIBLE-RISK (N1-N3). Fixes in 2ff3dc4; tests `test_a5_a6_*`, `test_a6_*` (N2 mutation-checked).

| # | Sev | Finding | Fix |
|---|---|---|---|
| N1 | MED | The new hedge back-off counted budget denials and gate vetoes, held the IOC escalation (IOC at 30 s instead of 15 s under a spent budget: a forced flatten), never reset, unbounded exponent | Backs off only after a VENUE refusal, only for maker hedges (an escalation never waits), resets once hedged, exponent capped at 5 |
| N2 | MED | Under STOP a cancel lost to a 429 or an error was never re-sent (pre-existing) | The STOP branch runs the stuck-cancel re-send |
| N3 | MED | Unwinds of dust under the venue minimum were refused every 0.5 s during a flatten (60 submits in 30 s) | Unwinds and flattens skip positions under the venue's minimum order |
| LOW | LOW | Overflow at n >= 1024; wrong-way maker-hedge cancels routine; nonce re-read double-counted; urgent re-trims on an unchanged stale reading (closed all markets in 60 s in a stale-data sim); sub-minimum positions re-triggered every 30 s; `0X` / comma phrase / `*_WALLET_KEY` holes | Capped; cancels of a hedge with the wrong side or size, or for a net that is gone, are urgent; +1 removed (the adapter's Rest counts it); urgent re-trigger inside recheck_s only when the reading got worse; nothing tradable: logged every 10 min, no trim; regexes widened |

Accepted: an alert stays up while a leg's equity reads <= 0 (it is the moment it matters); a 1 s budget wait plus the
adapter's nonce read can still outlive the 2 s approval age, in which case the adapter refuses it as stale and the
next tick re-sends.

---

# Audit 7 (fresh-context Sonnet, read-only, commit c49cd8c, 26 Oct 2026): PASS

Audit 6's N1, N2, N3 FIXED (N1: IOC escalation at 15.25 s with a starved budget, no flatten; N2: lost cancels
re-sent under STOP on the real adapter against a fake venue; N3: 0 dust submits). All six invariants VERIFIED. No
HIGH or MED. LOW fixes after the audit (tests `test_a7_*`):

| # | Finding | Fix / decision |
|---|---|---|
| N-A | The back-off was reset whenever the residual was under the naked tolerance, so a refused but hedgeable residual (ETH/SOL $11-15) retried every 0.25 s | Reset only when nothing hedgeable is left (net under the venue's own minimum) |
| N-B | The urgent re-trigger compared absolute distances across markets and was never reset | Compares distance / T; forgotten on a stall or a recovery |
| N-C | Dust skips used the padded minimum, so an exact-minimum lot was skipped | Dust = under the venue's own minimum (no padding) |
| N-D | Lost cancels under STOP can take about 60 s to clear at a nearly spent budget | Accepted: bounded by the venue's 60 s cooldown |
| N-E | A dirty-nonce urgent send at 59/60 leaves no budget for the adapter's nonce read; it is retried next tick | Accepted |
| LOW-4 | The naked tolerance grows with price (max($15, venue minimum)) | Accepted; design note section 6 says so |

---

# Audit 8 (fresh-context Sonnet, read-only, commit 2bace6c, 27 Oct 2026): FAIL, fixed (dYdX primary leg, XMR)

No HIGH; paper only, so no live exposure. Verified correct: the trade `side` is the taker (34 live trades vs the
mirror), funding units and sign on both venues, the snapshot/delta/tick/step handling, the taker gate's halts and caps,
the planner's direction, margin, level exit and cooldown, the paper-only gate. Repros
`scratchpad\audit8\repro\test_audit8.py` (R1-R10). Fixes and tests (`tests/test_dn_dydx.py`):

| # | Sev | Finding | Fix |
|---|---|---|---|
| M1 | MED | The taker gate never applied the primary book's guards: a 100 bps, crossed or 100 s stale dYdX book still let an IOC entry through (the post-only path vetoed it) | An entry needs every guard clear; an exit needs a book that is there, uncrossed and fresh (a wide book does not stop a reduce-only exit) |
| M2 | MED | The 120 s REST re-sync overwrote the WebSocket mirror with an older, truncated snapshot and dropped the deltas received meanwhile: ghost top-of-book levels up to 55 bps, up to 28.5 s, ~15% of the time (live A/B) | No REST book at all. Every `resync_s` (300 s) the feed unsubscribes and resubscribes `v4_orderbook`: the snapshot arrives in order on the same socket and replaces the mirror atomically. Live A/B, 6 min, resubscribing every 45 s vs a pure-WS mirror: every top-of-book difference lasted 0.3 s or less (two sockets' delivery timing), and the REST top matched each mirror 17-18 times of 23 |
| M3 | MED | "At most half the depth" summed every level inside the 40 bps limit: one slice could take 12x the touch, 27.6 bps through it | A slice takes at most `taker_depth_frac` of the size quoted within `taker_touch_bps` (5) of the touch; slices on one market at least `taker_gap_s` (10 s in the XMR config) apart |
| M4 | MED | The carry EMA started from the first poll (one spike set it), and the level exit ran on the 84 h EMA: 199 h to leave a vanished premium, 99 h and $10.5 per $1,000 a leg when dYdX paid longs 0.01 %/h | `carry.seed_h` starts both EMAs from settled hourly history (dYdX `historicalFunding`, Lighter `/api/v1/fundings`; 336 h in the XMR config, journaled `carry-seed`). Optional `carry.exit_tau_h` (a faster EMA for the level) and `carry.exit_shortfall_pct` (leave once the carry given up under the level, summed over the hours, reaches a budget: paying exits sooner). The exit-variant backtest (README 6b) picked the budget at 0.096% on the slow EMA (free in normal times, out 11-20 h sooner in a collapse); a faster EMA cost $11 a month, so `exit_tau_h` stays off |
| L1 | LOW | Uncross dropped the whole side not just updated, deleting good levels when the update was the transient one | A crossed book is held `cross_hold_s` (2 s, the gate refuses a taker order meanwhile); then the crossing level updated least recently goes, whichever side |
| L2 | LOW | One IOC per market was enforced only by the controller | The gate refuses a second entry/exit IOC while one is live or in the same batch |
| L3 | LOW | `entry.mode: taker` and Lighter mainnet/testnet hedges validated on a TxFlow pair; the dYdX reference placeholder dropped the core's "no reference symbols" check for every pair | Both refused unless the primary is dYdX; the placeholder applies to dYdX pairs only |
| L4 | LOW | A 30 s receive timeout reconnected a healthy quiet socket (below `feed_silent_s`); the back-off reset on every connect | Timeout = 2 x `feed_silent_s` (at least 60 s); only a connection that lived 60 s resets the back-off |
| L5a | LOW | Paper IOCs never depleted the mirror: the next slice took the same quote again | `DnPaperExchange(eat_s=30)` on both legs of a dYdX pair: a taken quote stays taken for 30 s |
| L5b | LOW | dYdX paper liquidation used the book mid, not the oracle | The liquidation distance takes, per position, the worse of the mid and the oracle polled in the last 5 min (a short: the higher); P&L stays on the mid |
| L5c | LOW | Hourly funding was booked at the last polled rate however old | Skipped and journaled `funding-skip` when the rate is older than `funding.stale_s` |
| L5d | LOW | The start journal printed `leverage.txflow 5` beside `primary 2` | Prints the leverage each leg actually uses |

Also measured by the auditor: Lighter XMR's top levels hold only 0.8-1.2 XMR ($500-700), and the dYdX mid sat 60-80
bps above Lighter at 14:2x SGT. That basis is unhedged P&L (the backtest puts its sd at about $29 per $1,000 leg per
round trip).

Found by the XMR paper run after the fixes (27 Oct 15:42 SGT): the legging guard measured a naked leg from its own
fill price. A taker fill crossed the spread, so on dYdX XMR it sat 23-24 bps from the mid and tripped the 15 bps
limit 0.01 s after every slice. No unwind followed (the hedge IOC was in flight), but each trip logged an ERROR and
set the 300 s entry cooldown. Fix: in taker mode the guard measures from the mid the fill left (how far the market
moved while naked). Test `test_a_taker_fill_in_a_wide_book_is_not_a_legging_breach`, mutation-checked (fails on the
old reference).

---

# Audit 9 (fresh-context Sonnet, read-only, commits a160db1 + b606066, 27 Oct 2026): FAIL on one config value, fixed

Audit 8 re-verified with its repros: M1, M2, M3, L1-L5d FIXED; M4 PARTLY (the seed is right; the exit is faster when
dYdX charges the short: 47 h / $14.3 at -0.03 %/h, was 72 h / $21.9; a premium that only vanishes still takes about
199 h, as backtested). M2 live: 27 resubscribe cycles, no errors or stray snapshots; the resubscribed mirror differed
from two pure-WS mirrors by at most 0.46 s. b606066 fixes the legging trip; a real 30 bps move still flattens.
Suites 524 / 525 passed; all 21 `config.dn-*.yaml` validate. Fixes (tests `test_dn_dydx.py`, audit 9 section):

| # | Sev | Finding | Fix |
|---|---|---|---|
| N1 | MED | `book_stale_s: 900` in the XMR config left the stale-book guard and the loss-halt trust check almost inert: a 100 s old or frozen mirror still traded | `book_stale_s: 30`, `feed_silent_s: 20`. Live, 5 min: dYdX and Lighter XMR books update at p50 0.1 s, p99 0.3-0.9 s, max 1.2 s (audit 10's sample: Lighter book max 3.55 s, any message 1.95 s; still 8x inside the limits) |
| N2 | LOW | An indexer `error` reply was dropped silently; a failed resubscribe send killed its task silently | An error reply raises and the feed reconnects; a failed send closes the socket (reconnect) |
| N3 | LOW | "Paying exits in hours" overstated the budget on the 84 h EMA (47-89 h) | Docs and comments say "sooner" (about 2 days instead of 3 at -0.03 %/h) |
| N4 | LOW | The legging reference was the mid at the first guard tick, which can already include part of a move | The mid at the fill (`Fill.mid`, within 5 s), else the mid now; mutation-checked |
| N5 | LOW | Crossed-book state survived a reconnect; a crossed snapshot always dropped asks on a tie | Cleared on reconnect; a tie drops the side with fewer crossing levels |
| N6 | LOW | `_below_since` / shortfall not persisted (a restart postponed the exit); a gap between plans was added in full | Saved and restored with the plans; one plan adds at most 2 x `plan_every_s` |
| N7 | LOW | Paper `eat_s` 30 s vs the 10 s `taker_gap_s` | Kept on purpose: nobody measured how fast dYdX quotes refill, so paper assumes the slower refill (later slices fill partly or deeper: conservative) |
| N8 | LOW | `taker-in-flight` (gate and controller) had no stale escape | An IOC older than `hedge.stale_s` no longer blocks |
| N9 | LOW | Module docstring still listed the REST re-sync | Removed |

Not changed: a crossed book with no further message for that market stays crossed until one arrives or the 300 s
resubscribe (XMR sees about 87 book messages a second); the gate refuses taker orders on it meanwhile.

---

# Audit 10 (fresh-context Sonnet, read-only, commit 9cb2960, 27 Oct 2026): PASS

Audit 9's N1-N6, N8, N9 FIXED (N7 kept on purpose). No HIGH or MED. The five audit-9 tests fail on b606066 and pass
on 9cb2960; suite 530 passed. Live 330 s: no false stale or outage event in the running XMR bot. A venue marked down
only blocks new orders; the outage flatten needs 60 continuous minutes (no flatten at 59.3 min, flatten at 62.3).
LOW fixes after the audit (tests `test_dn_dydx.py`, audit 10 section):

| # | Finding | Fix / decision |
|---|---|---|
| F1 | The gitignored `config.dn-xmr-2x.yaml` (not running) still had the 900 s stale limit and no seed, budget or slice gap | Regenerated from the example at 2x ($600 a venue) |
| F2 | The level-exit clock is restored at any age while the carry EMA is restored only under 2 h | Kept on purpose and documented: the EMA is re-seeded from settled history, so the exit is due at once only if the premium is still under the level |
| F3 | A malformed `shortfall` entry raised IndexError out of the controller's constructor | IndexError joins the "state file unreadable: start PAUSED" path |
| F4 | `hedge.stale_s` now also ends `taker-in-flight`, unvalidated | Taker mode requires `hedge.stale_s >= 5` |
| F5 | The failed-resubscribe close and the reconnect clearing had no test; a raising `close()` would kill the task silently | `close()` wrapped; one test drives `run()` with a fake socket through both |
| F6 | Leftover "in hours" wording | Reworded |
| F7 | Audit 9's Lighter max gap (1.2 s) vs audit 10's 3.55 s | Both stated; the 30 s limit is 8x above either |
