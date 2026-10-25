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
