# Work log: night of 12 Dec 2026 (Claude, working alone)

Jenson's request at about 01:30 (UTC+8): work on the bot alone "just like last night" and stop at 80% usage.
My reading: review, fix, test and improve the Lighter two-account pair, paper only, and stop when the 5-hour usage
meter reads 80%. All times are local (UTC+8).

## Start (01:35)

- Usage: 5-hour limit 14% (resets 02:50), weekly 2% (all models) and 4% (Fable).
- The three paper runs are alive, no errors since the last check, no restarts since 09:02 on 11 Dec:
  BTC equity 499.92, SOL + XRP 499.86, GOOGL + NVDA 499.78 (each started at $500).
- `D:\lighter-bot` is clean at `0517eb8`; nothing was changed there.

## 1. Independent audit of the 11 Dec code (started 01:43)

- A separate copy of the code for auditors: worktree `.claude\worktrees\aud-dec12`, branch `aud-dec12`. Each
  finding is a failing test under `tests\audit_dec12\`, rated HIGH, MED or LOW (the convention of AGENTS.md).
- Eight auditors, one per area (direction rule, funding booking, hedge sizing, risk and trims, data feeds, the
  paper exchange model, config and start-up, tools and reports). A second reviewer per area then tries to refute
  each finding. Workflow run `wf_918212e9-4e0`.
- The first attempt (eight auditors on the session's own model) used 18% of the 5-hour limit in under five
  minutes without one test written. I stopped it at 53% and ran it again on a cheaper model (Opus) with a strict
  call budget and "write each test to disk as soon as it fails". That cost a few percent for all eight areas.
- Results: section 3.

## 2. Could a different direction rule be right more often? (01:45-01:55)

Scratch script `rule_lab.py` (not in the repo): about 150 rules of four kinds (count over a window, a run of
hours, two kinds of moving average) on 22 weeks of settled funding, 42 markets with more than $100,000 a day on
Robinhood Chain. Every rule decides an hour from the hours settled before it; each half of the history is scored
apart; a turn costs 7 bps.

| Markets | Rule | Boosted | Wrong | Turns a week | Funding left, $ a week per $1,000 |
|---|---|---|---|---|---|
| 22 crypto | 48 h, lead 6 (the bot's) | 33.6% | 11.1% | 0.7 | +0.44 |
| 22 crypto | 24 h, lead 6 | 34.7% | 10.0% | 0.8 | +0.51 |
| 22 crypto | knowing every hour in advance | 44.7% | 0% | 9.7 | -4.86 |
| 20 stocks and metals | 48 h, lead 6 | 25.9% | 7.4% | 0.5 | +0.06 |
| 20 stocks and metals | 24 h, lead 6 | 26.2% | 7.1% | 0.5 | +0.08 |
| BTC, SOL, XRP, GOOGL, NVDA | 48 h, lead 6 | 40.1% | 9.5% | 0.8 | +0.12 |
| BTC, SOL, XRP, GOOGL, NVDA | 24 h, lead 6 | 41.4% | 8.2% | 0.8 | +0.17 |

- The best rules of every kind land within 2 points of each other: about 1 to 2 points more boosted hours than
  the bot's rule, with the same number of turns, in both halves of the history. No rule comes near "knowing in
  advance", and that one loses money on the turns.
- `window_h: 24` with `lead: 6` is a setting, not a code change. I did not change the running bots: the gain is
  small, and a change in the middle of the week would mix two rules in one result. Worth setting at the next start.
- **The slightly larger hedge is not built, and I now think it should not be.** Lighter's own example (a $50
  hedge on a $100 position earns 1.75x; full is 2.5x) fits a boost that grows evenly with the hedge:
  1 + 1.5 x hedge / position. On that reading a hedge 1 to 3 bps short in dollars loses 0.002% to 0.005% of the
  points. Hedging more than the position would only pay if the boost went in steps, which the example speaks
  against, and it would make the two sides unequal in units everywhere the code now checks that they are equal.
  It stays question 3 for Lighter support.
- Why the stock run is "wrong" so often since it started: GOOGL's and NVDA's gap turned negative late on 10 Dec,
  just before the run began, and the rule needs a clear lead before it turns. Most hours with a gap sit in long
  runs of one sign (70% of GOOGL's are in runs of 24 hours or more), so this is the cost of a turn in the gap, not
  a fault.

## 3. What the audit found (02:00-02:16)

21 findings, each a failing test; a second reviewer confirmed 20 and judged one test wrong (feeds-1). The tests
are in `tests/audit_dec12/`; the full list with the reviewers' reasoning is `FINDINGS.json` on branch `aud-dec12`
(local, not pushed).

| Id | Rated | What is wrong |
|---|---|---|
| hedge-2 | MED | After a direction change, a leftover of the old side under the minimum order blocks the new side for good |
| hedge-1 | MED | A partly filled last entry slice is cancelled; the primary stays off the size grid the hedge can match |
| hedge-3 | LOW | The console exit leaves both legs open after partial fills |
| hedge-4 | LOW | The 5% padding of the minimum order refuses a hedge of exactly one size step |
| risk-1 | MED | A risk trim brings back a position the planner is closing or turning |
| risk-2 | LOW | A risk trim can raise a target that a planner cut had lowered |
| gaprule-1 | MED | A restart in the middle of a turn takes the old direction again for another 4 hours |
| gaprule-2 | LOW | After a restart, the re-entry after a turn waits for the cooldown |
| paper-1 | MED | A paper fill counts taker size that was already spent at better prices |
| paper-2 | MED | A trade and the book update for the same trade shorten the paper queue twice |
| paper-3 | LOW | A trade stamped before an order rested can still fill it |
| paper-4 | LOW | Two paper IOCs in a row take the same displayed liquidity twice (guard was on for dYdX only) |
| feeds-2 | MED | A Lighter data socket that only gets server pings is never reconnected |
| feeds-1 | (test wrong) | Trades printed while the socket is down never reach the paper fill model: real, but not fixable by replaying them |
| funding-1 | LOW | The report counts a funding hour twice when a restart wrote it twice (the ledger is right) |
| funding-2 | LOW | The primary's funding rate is stamped fresh even when its stats stream has gone quiet |
| config-1 | MED | `risk.daily_loss_usd` and `risk.max_order_usd` accept `.inf` and `.nan`, which switch the limits off |
| config-2 | LOW | A horizon of 0 hours passes validation, then every plan divides by zero |
| config-3 | LOW | Two different config files can map to one channel (lock, log, journal, state file) |
| tools-1 | LOW | The backtest never charges a turn that lands on the first hour of the test window |
| tools-2 | LOW | The market scan's `--books` cost comes from the few samples that could fill, and hides that most could not |

Checked and found right by the auditors, among others: the sign of the gap and of each leg's funding cash, the
48-hour window, no hour booked twice or missed in the three runs' journals, the restart of the hour counters.

Also checked by me against the exchange (02:00): every `gap` and `funding` record of the last 40 hours in all
three runs equals Lighter's own settled rows. 0 differences.

## 4. Fixes

- **02:55, on the running bots:** commit `ba8dcc4` (hedge-1, hedge-2, hedge-3, risk-1, risk-2). Written by one
  agent to my design, attacked by a second (it found a real regression in the trim's "deeper" test and that
  hedge-1 was only half fixed), repaired by a third, then read line by line by me. 766 tests pass. All three
  bots restarted mid-hour and resumed their positions (BTC 0.0143, SOL 5.856, XRP 435, GOOGL 1.3176, NVDA 2.843,
  both legs equal), no errors. Reason for the hurry: NVDA's count stood at -2 and falls about 2 an hour, so the
  stock run's first turn was due around 04:00.
- **03:35, committed in the build worktree, not yet on the bots:** hedge-4, gaprule-1, gaprule-2 and one more
  restart rule the reviewer of `ba8dcc4` asked for (a leftover under the venue's minimum is not adopted as a new
  plan). Same three steps (engineer, attacker, repair) and my own reading. The attacker found that without the
  5% padding a risk trim of exactly one minimum order was never sent (a float a hair under 0.0002 BTC); fixed.
  The minimum order is now: the venue's size minimum exactly, its dollar minimum plus 5%.
- **Still running at 03:35:** workflow `wf_96466d12-98d` in worktree `.claude\worktrees\fixes-b` (branch
  `fixes-b`, from `0517eb8`, nothing committed there by the agents): paper-1 to paper-4, feeds-2, funding-1,
  funding-2, config-1 to config-3, tools-1, tools-2. Plan: read its diff, commit it there, cherry-pick onto
  `overnight-fixes`, full suite, then one more mid-hour restart of the three bots with everything.
- Bot pids since the 02:55 restart: BTC 25344, SOL+XRP 41788, stocks 42320.
- **03:37, on the running bots:** commit `7ade766` (the 03:35 item above). 828 tests. Restarted mid-hour, all
  three resumed with their positions, no errors.
- **03:48, on the running bots:** commit `aa4a085`: paper-1 to paper-4, feeds-2, funding-1, funding-2, config-1
  to config-3, tools-1, tools-2. Two engineers, an attacker (verdict "ship", six small problems), a repair, my
  own reading of the paper, feed, app and channel changes. 940 tests pass, 3 marked as known-open. Before the
  restart I checked that the three running configs load and keep their channel names under the new code.
  **From 03:48 on 12 Dec the paper fill model is stricter** (fewer or later maker fills, never more; a quote one
  of our IOCs took stays out of the paper book for 30 s, `paper.eat_s`). Numbers before and after that minute
  are not strictly like for like; the direction of the change is against the bot.
- Found by the new clock check at once: **this laptop's clock runs about 1.1 s behind Lighter's**. The paper
  model now corrects trade times by it. Nothing else in the bot depends on a clock that exact, but it is worth
  a look at Windows time sync.

### Accepted, not changed

- An urgent deleverage now closes the whole old side of a market that is turning or exiting, with taker orders.
  A non-urgent one can log `delever_stalled` once in that case. Both are the safe direction.
- feeds-1: trades printed while the data socket is down never reach the paper fill model. Replaying them later
  would fill orders at stale prices, so it stays as it is; the test is marked as open.
- paper-4 for the market maker's own exchange class (not used by the pair runs): open, marked in the tests.
- The paper state file does not record which config file wrote it (the reviewer's extra advice for config-3).
- `docs/delta-neutral.md` section 11 was built with the old backtest; tools-1 moves its weekly net by about
  $0.004 to $0.023 per $1,000. Not regenerated.

Bot pids since 03:48: BTC 9184, SOL+XRP 37232, stocks 42996.

## 5. The first real direction change (04:00)

At 04:00 the stock run's NVDA count reached -8 and the rule turned it from short to long, on the code that had
gone live twelve minutes before. From the journal: the short (2.843) was closed with resting buy orders between
04:00:35 and 04:02:19, each fill hedged by a taker order on the other exchange within 0.5 to 1.8 s; both legs
passed through exactly 0; the long was opened in two slices (1.556, then 1.099) by 04:03:16. End state +2.655 /
-2.655, nothing unhedged, no error. Cost of the whole change: about $0.15 on about $1,400 traded (legging went
from $0.03 to $0.18). The first exit order was repriced 14 times in 70 s before it filled: NVDA's quote moves
fast in US market hours.

## 6. A second audit, of tonight's own changes (03:50-04:20)

Five auditors, each with one area: tonight's order-core changes taken together, the new paper model, clock and
calendar edges, the paths that close positions, and the live journals after four restarts. 21 findings, 17
confirmed by a second reviewer. Tests in `tests/audit_dec12b/` and `tests/audit_dec12c/`; the list with the
reasoning is `tests/audit_dec12b/FINDINGS.json` on branch `aud2-dec12` (local).

The journals came out clean: across every restart the positions, the counters, each funding hour and each gap
record are there exactly once, and the report's numbers equal a recount by hand.

| Id | Rated | What was wrong | Now |
|---|---|---|---|
| combo-1 | MED | A partly filled reduction toward a size off the pair grid was cancelled; the legs stayed unequal (0.0065 against 0.0070 in the test) | fixed |
| combo-2 | LOW | Repricing a close whose remainder is under the venue's minimum left that remainder for good | fixed |
| combo-3 | LOW | An urgent risk cut left the primary one small step off the hedge | fixed |
| exits-5 | MED | The list of fills waiting for a hedge was never pruned; a flatten left a phantom entry that later set off a forced flatten | fixed |
| exits-4 | MED | A flatten started by an exchange outage was forgotten by a restart, and the bot re-opened the leg it had closed | fixed |
| exits-1 | LOW | The unwind refused to sell a long of exactly the venue's minimum | fixed |
| exits-3 | LOW | New on 12 Dec: the unwind's minimum rounded one step too far and sent twice the size asked | fixed |
| clock-1 | MED | Hours slept through before Monday 00:00 UTC were booked into the new week | fixed |
| clock-4 | MED | After the first week ends, the report showed the finished week's ledger, not the current one | fixed |
| clock-2 | LOW | A restart across Monday dropped the old week's saved ledger | fixed |
| clock-3 | LOW | A clock stepped back across Monday archived the old week twice, the second copy empty | fixed |
| clock-5 | LOW | A loss past the daily limit that was still there after 00:00 UTC never halted | fixed |
| paper2-1 | MED | A trade the book showed first was counted twice for an order not yet activated | fixed |
| paper2-2 | MED | New on 12 Dec: the same for an order that joined just after the book update | fixed |
| paper2-4 | LOW | New on 12 Dec: a queue cut never expired on a busy level | fixed |
| journal-1 | MED | The report summed every run in the folder but took its ledger rows from the last run | fixed: last run by default, `--all`, `--run N` |
| journal-2 | LOW | A hedge delay was paired across two runs (days long) | fixed |

Judged not faults: a net of exactly one minimum hedge is hedged by a resting order that never escalates (by
design); the learnt clock skew dropped after a quiet spell (improved anyway); a late trade after a queue-keeping
modify (TxFlow primary only); slept hours missing from the ledger's hour counters (by design).

- **05:13, on the running bots:** commits `1e773df` (order core, state, calendar) and `9c0527c` (paper, report).
  Each written by engineers, attacked by a reviewer (both said "ship" with small problems, all repaired), read by
  me. 1,094 tests pass. Restarted mid-hour, all three resumed (NVDA's new long included), no errors.
  **From 05:13 the paper model changed once more**: stricter where a trade was counted twice, and one case
  looser than the 03:48 code (a trade message that arrives while our order is still on its way now uses up its
  own queue cut, so it no longer swallows the first real fill); never looser than the exchange.
- The hour paid at Monday 00:00 UTC is now booked into the old week (it was held on Sunday). Each Monday the
  journal gets one corrected `epoch` record for the old week.
- `tools/dn_matrix.py` counted a resumed run's whole ledger again at every restart (it was written when a paper
  restart began from zero). Fixed; on the live folders it now equals the ledger (SOL+XRP $745.53, stocks
  $1,418.02 of primary volume).

### Still open after round two

- Before any live trading: confirm that Lighter's account messages update the position before the fill callback
  runs (the pruning of exits-5 relies on it; paper does).
- `_loss_seen` and the midnight carry are not saved: a restart inside the 20 s confirm window forgets a pending
  loss check (as before).
- In carry mode (the hourly rule off), a restart in the middle of an exit still adopts the remainder with a fresh
  hold. The three runs use the hourly rule.
- The paper model's in-flight queue cuts are reasoned, not measured against a recording of book and trade
  message order.
- The supervisor's own deadline and a resumed run's saved deadline can differ by the downtime; unproven, not
  examined further.

Bot pids since 05:13: BTC 18112, SOL+XRP 36176, stocks 39900.

## 7. A third audit: the edges around the trading core (05:20-06:45)

Four auditors: the paper exchange under random simulation (90 runs of 4,000 steps with invariants checked after
every step), the supervisor and the start-up, the console commands at awkward moments, and every printed number
of the report and the tools against a recount by hand. 18 findings, 13 confirmed. Tests in
`tests/audit_dec12d/`; the list is `tests/audit_dec12d/FINDINGS.json` on branch `aud3-dec12` (local).

The numbers came out right: every figure of the report, `dn_points`, `dn_matrix` and `dn_weekly` equals the
recount on the three live journals; NVDA's turn is scored with the side that was held when the hour was paid.

| Id | Rated | What was wrong | Now |
|---|---|---|---|
| papersim-1 | MED | Paper filled a reduce-only order past the position: a resting close could take a leg through zero, or open one from flat. A real exchange never does | fixed: held to the position at fill time; with nothing to reduce the order is cancelled |
| super-1 | MED | Order books later than 40 s at a start ended the run for good: exit 2, which the supervisor reads as a config problem. One network blip during a restart would have ended a week-long run | fixed: clean shutdown, exit 1, retried after 30 s (works with the supervisors already running) |
| papersim-2, -3 | LOW | An IOC cancelled on its way never executed, and could fill as a maker meanwhile | fixed |
| papersim-4 | LOW | A record leaked for every order modified on its way and then refused | fixed |
| papersim-5 | LOW | An order arriving while its book resynced joined at the front of the queue with no post-only check | fixed: it waits for the first ready book |
| papersim-6 | LOW | New on 12 Dec: a stale queue cut swallowed the first real trade after an order rested | fixed |
| console-1 | LOW | New on 12 Dec: `kill` stopped the flatten of a loss halt carried over midnight | fixed: its own saved flag, cleared only by `resume` |
| console-4 | LOW | `kill` cancelled a partly filled entry and left the primary larger than the hedge could match | fixed: the excess is trimmed, reduce-only |
| console-5 | LOW | `exit` while paused promised an exit that could not run | fixed: the reply says so; `kill` and `exit` replies are true during a flatten |
| console-6 | LOW | A console direction for a market not in `dn.boost.directions` was accepted, then lost at a restart | fixed: refused, naming the config key |
| super-2 | LOW | `--fresh` was used up by a first start that died before it took effect | fixed (supervisor: from its next start) |
| super-4 | LOW | A restart in the run's last 0.18 s got `--hours 0.0000`, read as "no end" | fixed |

Judged not faults: `boost SYM auto` restarts the rule from the console's direction (console-3); `resume` with
STOP present clears the flags before refusing (console-2); `dn_matrix` on a testnet folder (tools-1); the
report's two hour counts (tools-2). Known already: super-3.

- **06:42, on the running bots:** commit `17fb6af`. Written by two engineers, attacked by a reviewer (three
  problems, all repaired; the worst: the first papersim-6 fix made paper fill too easily in one case), read by
  me. 1,195 tests pass; the direction-change fuzz tests pass. Restarted mid-hour, all three resumed, no errors.
  **From 06:42 the paper model changed a third time**, again only toward the exchange: a reduce-only order no
  longer over-fills, and an order placed during a data reconnect no longer jumps the queue.
- The supervisors of the three runs still run the code they were started with: the
  supervisor changes of this night (`--fresh`, `--hours`) take effect at their next start. Nothing they do in
  the meantime depends on them.
- `tools/dn_points.py` read the last ledger record of the file; from Monday it could have shown the finished
  week as the current one for a few minutes. Fixed the same way as the report.

### Still open after round three

- super-3: if a supervisor is started again after a resumed run's saved end time, it opens a new run.
- An IOC and a cancel that arrive at the same instant are settled for the cancel (hedge leg, equal latencies).
- No cap on restarts when a venue stays down: the bot is retried every 30 s until the run's end time.
- The trim of console-4 also runs under other halts (rate halt, exchange halt); never under STOP.
- Everything under "Still open after round two" except the points noted as fixed above.

## 8. A check of round three itself (06:45-07:05)

Two more auditors read only round three's change. The paper exchange part came out clean: the real controller
driven on two paper exchanges through turns, flattens and a book resync ends flat or equal and opposite, and a
capped or cancelled reduce-only order is noticed and counted from the real fill. The new trim under a halt
(console-4) had three small faults, all LOW, now fixed:

- ops-1, ops-2: it also trimmed the primary of a partly filled exit, where the hedge is the larger leg, which
  made the net larger (and with the hedge venue down left a hedge step uncovered). It now trims only what the
  hedge does not cover.
- ops-3: a trim that could not fill (a book wider than the slippage cap) was sent again on every tick, about
  120 orders a minute during a pause. It now waits 2 s, 4 s ... 30 s between tries.
- ops-4, judged not a fault after reading the code: the start-up's shutdown runs a health check that keeps a
  restored outage start when the feeds are really down.

Of the five live markets, XRP and NVDA have different size steps on the two exchanges and could reach the trim,
and only under a halt with a partly filled order. No halt happened between 06:42 and the fix.

- **07:05, on the running bots:** commit `5e5fc8d` (the trim fix). 1,204 tests pass. Restarted mid-hour, all
  three resumed with the same positions, no errors. The 07:00 hour (the first full hour on round three's code)
  was booked once per market and leg.

## End of the night (07:10)

- Three audit rounds and one check: 20 + 17 + 13 + 3 confirmed faults, all fixed except the ones listed as open.
  Tests went from 766 to 1,204. Six commits of code on the bots: 02:55, 03:37, 03:48, 05:13, 06:42, 07:05.
- The paper fill model changed at 03:48, 05:13 and 06:42, each time toward what the exchange would do. Numbers
  of the three runs from before 03:48 on 12 Dec were made with an easier model: compare whole days from 12 Dec.
- The three runs were restarted seven times this night (75 to 90 s down each); positions, ledgers and the run's
  end time carried over every time. State of the runs at 07:07: BTC short 0.0143, boosted hours 15 of 23;
  SOL+XRP short, 19 of 46; GOOGL short and NVDA long (turned at 04:00), 3 of 44. Each run within $0.30 of its
  start.
- Bot pids since 07:05: BTC 17632, SOL+XRP 38448, stocks 15156. Supervisors unchanged since 11 Dec.
- Local worktrees with the audit tests and finding lists, safe to remove: `.claude/worktrees/aud-dec12`,
  `fixes-b`, `aud2`, `fixes-e`, `aud3`, `aud4` (branches `aud-dec12`, `fixes-b`, `aud2-dec12`, `fixes-e`,
  `aud3-dec12`, `aud4-dec12`).
