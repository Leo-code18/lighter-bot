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
