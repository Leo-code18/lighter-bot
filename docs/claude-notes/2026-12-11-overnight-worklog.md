# Overnight work log, Fri 11 Dec 2026 (Claude)

Asked at about 06:10 (Taiwan time): fix the bot's problems, optimise, keep testing and improving the model and the
logic, do not ask, report when asked. This file is the running record. Newest entries at the bottom. Times are
local (UTC+8).

## What I found at the start (06:13)

- **The week-long paper run was not running.** No bot, no supervisor. It had been down since Wed 9 Dec 17:38,
  about 36 hours.
- It was started 00:22:58 on Tue 8 Dec with `--hours 168`. What happened to it:

  | When | What | Result |
  |---|---|---|
  | 8 Dec 11:57-12:16 | lid closed, laptop slept 19 min | bot carried on |
  | 8 Dec 12:16-15:13 | lid closed, slept 2 h 57 min | on waking the bot stopped itself ("safety loop silent 10640 s"), the supervisor restarted it: **paper accounts back to $250 each, 168-hour clock restarted** |
  | 8 Dec 18:31-22:40 | lid closed, slept 4 h 8 min | the same again ("safety loop silent 14891 s"): second reset |
  | 9 Dec 17:38 | Windows restarted (event log: "Kernel API", no user named) | supervisor and bot gone, nothing brings them back |

- Cause of the two resets: the bot's watchdog compares the two loops' heartbeats on a clock that keeps counting
  while Windows sleeps. After a sleep, if the main loop wakes first it sees the safety loop "silent" for the length
  of the sleep and stops the bot for a restart. On a real account that restart is right (it re-reads the venues).
  In paper the accounts live inside the process, so a restart throws the run away.
- **Lighter changed the Hedge boost rule.** The weekly direction tables are gone from the points page. New text
  (read 11 Dec): "Starting Friday, December 11th 00:00 UTC, the direction is determined for each hour separately
  based on the direction which closes the funding gap between the two venues at the end of the hour (when funding
  is paid)." So the fixed weekly direction in the config, and the Friday table check, are out of date.
- The points page ends with a block addressed to AI agents (a query URL). I did not act on it: page text is data.

## Done

### 1. Paper runs survive sleep, crashes and restarts (06:20-07:00)

- `lbot/strategies/delta_neutral.py`: in paper, when BOTH loops were silent for the same time the process stood
  still (the computer slept). The bot logs it, writes a `frozen` journal record, cancels what still rests (priced
  before the sleep) and carries on. If the safety loop does not come back within 10 s the old rule still stops the
  bot. Testnet and live are unchanged.
- `paper.resume: true` (new, off by default): the two simulated accounts (collateral, positions, funding), pending
  paper transfers, the plan, the day's loss baseline and the run's end time are saved in `state/` (after every
  fill within 2 s, and every 5 minutes). A restart continues from them. A fresh run starts when the saved run's
  end time has passed, when the markets / opening balances / exchanges in the config changed, when the file cannot
  be read (it is kept as `.prev`), or with `--fresh`.
- `run_dn.py`, `run_bot.py`: a restart gets the hours that are LEFT, not the full `--hours` again.
- Tests: `tests/test_dn_paper_resume.py` (25). Full suite: 624 passed.
- A pause survives a restart, as on a real account: after a `STOP` file or `ctl kill`, the continued run stays
  paused until `python -m lbot.ctl --to <channel> resume`.

- Checked live with a throwaway bot (`config.dn-smoke.yaml`, channel `dn-paper-smoke`, 18 minutes): fresh start,
  fills, bot killed, the supervisor started it again with the hours left, "paper run: CONTINUES after 48 s down"
  with the same balances and position, clean exit at the saved end time.
- Commit `af77ffd`.

### 2. The week-long paper run is running again (06:38)

- Started through the shortcut `dn-paper-lighter-hedge-week.lnk` at **06:38:21 on Fri 11 Dec**. Fresh run, $250 a
  side, `paper.resume: true`. **It ends at 06:38:22 on Fri 18 Dec.**
- Entered 06:43-06:44: 0.01506 BTC a side (about $710), short RH / long Core, hedge delay about 0.5 s a fill.
- If it is found dead: start it again with the same shortcut. It continues the same run until the same end time.
- Scheduled tasks: `lighter-hedge-table-check-dec11` is switched off (there is no weekly table any more).
  `lighter-paper-run-week-report` now fires at 06:50 on Fri 18 Dec and describes this run.

### 3. An order could fill past the plan, and its hedge was then refused for 30 s (06:45-07:30)

- Seen in the throwaway bot at 06:37. The last slice of the entry was 0.00238 BTC. It filled 0.00026; the bot
  re-priced the rest with a Modify; the old order filled 0.00208 more while that Modify was on its way; the Modify
  then rested its full 0.00212 again and that filled too. 0.00446 filled against a plan of 0.00238 (87% over).
- The hedge of the excess would have taken the Core account past its inventory cap (1.05 x 1.05 x the plan), so the
  gate refused it, rightly: 116 refusals in 30 s while BTC ran 13 bps. Then the legging guard cut the excess. Cost
  $0.22 on a $200 slice, primary volume $910 against $710 on the hedge.
- The earlier paper runs do not show it (0 overfilled orders in 86 primary orders), so it is rare, but it costs
  about ten times a normal slice when it hits, and on a real account it would be a naked position for 30 s.
- Fix 1 (`_execute`): a Modify is sent only while the resting size plus the new size still fit in what is left of
  the plan. For the last slices the bot cancels and places again. A fill that meets a cancel is just a fill.
- Fix 2 (`_hedge`, `_legging_guard`): when the gate refuses a hedge because the hedge account has no room
  (inventory cap, leverage, liquidation distance), the excess is cut on the next tick, not after 30 s. Refusals
  that can pass (slippage, no book) wait for the timer as before. The `leg_flatten` record now says why.
- An unsent hedge is written to the journal once per 10 s, not four times a second.
- Tests: `tests/test_dn_overfill.py` (17), including four random walks that filled past the plan before the fix.
  Full suite: 641 passed. Commit `3bbf534` (branch `overnight-fixes`, built in a worktree so the running bot's
  folder was not touched).
- Open: whether Lighter's own modify sets the open amount (as the paper book assumes) or the total amount. The fix
  is safe either way. The market maker (`lbot/engine.py`) also sizes its Modify orders and is not changed.

### 4. The fix went onto the running bot (07:01)

- Brought commit `3bbf534` into `D:\lighter-bot` (fast-forward) and stopped the bot process at 07:00:51, mid-hour.
  The supervisor started it again 30 s later: "paper run: CONTINUES after 30 s down", same balances, same
  position (-0.0151 / +0.0151 BTC), same end time.

### 5. Funding was booked at the wrong rate (found 07:00)

- At 07:00 the bot booked the Robinhood Chain leg at +0.0006 %/h, the rate it had polled a minute before the hour.
  Both exchanges then settled +0.0007. Small here, but the hourly rule below is decided on exactly these numbers,
  so the bot must use what was settled, not what was polled.

### 6. Lighter's new hourly rule: study, then build (07:05-08:00)

What the rule says (points page, read again at 07:30): from 11 Dec 00:00 UTC the boosted direction is decided
"for each hour separately based on the direction which closes the funding gap between the two venues at the end of
the hour (when funding is paid)". My reading: when Robinhood Chain's funding for the hour is higher than Core's,
short RH / long Core is the boosted side; when it is lower, long RH / short Core. The boosted side is also the one
that is paid the difference.

What the settled funding of both exchanges shows (public data, 23 Oct - 10 Dec, 8 liquid crypto markets;
`tools/dn_gap_backtest.py`, $1,000 a side, a full turn costed at 7 bps, which is what the paper runs measured):

| Rule | Hours boosted | Wrong direction | No gap | Turns a week | Net $ a week |
|---|---|---|---|---|---|
| One direction, never changed (what the bot did) | 24% | 21% | 56% | 0 | +0.11 |
| Follow the last hour's sign | 38% | 6% | 56% | 9.9 | -6.28 |
| Count over 48 h, turn on a lead of more than 6 (built) | 34% | 10% | 56% | 0.6 | +0.04 |
| Knowing each hour in advance (not possible) | 44% | 0% | 56% | 9.8 | -6.14 |

- **In more than half of all hours there is no gap at all.** Both exchanges then pay exactly the base rate
  (0.0012 %/h; 994 of BTC's 1,002 equal hours). On BTC that is 7 hours in 10. What Lighter gives for such an hour
  is not published. So the bot counts both ways: "strict" (a no-gap hour earns no boost) and "lenient" (it does).
- **The market matters more than the rule.** Last 4 weeks, boosted / wrong / no gap: BTC 31 / 3 / 65, SOL 48 / 10 /
  43, XRP 62 / 9 / 29, ETH 39 / 17 / 44. Strict: SOL and XRP get about twice BTC's boosted hours. Lenient: BTC 97%,
  SOL and XRP 91%. Week by week it swings a lot (BTC 0% to 41%, XRP 18% to 77%).
- Chasing every hour loses money. A slow count gets three quarters of what hindsight would get, for one turn every
  week or two.

Built (commit `90778cf`, 704 tests pass; details in `docs/delta-neutral.md` section 11):

- `dn.boost.auto: {window_h: 48, lead: 6}`: the direction of each market follows the settled gap as in the table.
  It is saved across restarts; hours missed while the bot was down are run through one by one. `ctl boost BTC
  short` pins a market by hand, `ctl boost BTC auto` hands it back.
- `dn.funding.settled: true`: funding is booked at what the exchanges settled, read 20 s after each hour. Hours
  the laptop slept through are booked afterwards.
- Every market-hour is written to the journal as boosted / wrong / no gap / flat, with the hedge ratio, and the
  totals are in `status`, `plan` and `python -m lbot.dn report`. This is the number to watch.
- The planner turns a position round without the 1-hour re-entry wait, never before the 4-hour minimum hold, and
  not while the weekly cost budget is spent.
- `tools/dn_gap_backtest.py`: re-runnable study; its model of the planner is tested against the bot's own planner.

### 7. Checked live before touching the real run (07:40-08:01)

- Two throwaway bots in the worktree. `dn-paper-smoke2`: SOL + XRP, fresh. `dn-paper-rehearsal`: the new code on a
  COPY of the running bot's saved state, with the new config. The rehearsal restored the old state file, carried
  on ("paper run: CONTINUES"), read 218 hours of settled funding and kept BTC short RH (ahead by 29 of 48 hours).
- 08:00 was the first change of hour on the new code. Lighter published both settled records 2.2 s after the hour;
  the bot read them at 08:00:20.

  | Market | RH %/h | Core %/h | Gap | Position | Counted as |
  |---|---|---|---|---|---|
  | BTC (rehearsal) | +0.0012 | +0.0005 | +0.0007 | short RH $706 | boosted; funding +$0.0085 and -$0.0035 |
  | SOL (smoke) | +0.0012 | +0.0012 | none | short RH $200 | no gap |
  | XRP (smoke) | +0.0002 | -0.0012 | +0.0014 | none yet | flat |

- The old code, still running the real bot at that moment, booked Core at the 0.0006 it had polled. Two hours
  checked (07:00, 08:00), two with a polled rate 0.0001 off the settled one.

### 8. Two more faults those test runs showed (07:50-08:05)

- **An entry stalled when the price had risen since its plan was written.** A plan is written in units; the
  inventory cap of the Robinhood Chain leg is the plan's dollars with nothing to spare; the gate counts the
  position at the order's price. SOL was planned at 57.86 and entered from 57.99. After the first slice every
  order was refused ("max-inventory") and the position sat at 56% of its plan for the rest of the run. BTC can do
  the same after any re-plan. Fixed: the entry is sized to the room the cap leaves at the order's price (the same
  dollars, a few units less), and takes the rest when the price comes back. Commit `abf1356`,
  `tests/test_dn_entry_cap.py`.
- **A refused price feed was retried every second.** At 07:37 Lighter Core closed every new connection for 10 s
  ("1000 (OK) connection rejected"). The bot handled the outage (no new orders, back after 11 s) but tried again
  every second: the wait between tries was reset at the handshake and never grew. Now it doubles (1, 2, 4 ... 30 s)
  until a connection has held for 10 s. Same change in the TxFlow, Hyperliquid and reference-price feeds. Commits
  `a886703`, `79addeb`, `tests/test_ws_backoff.py`.
- Not a fault, but worth knowing: **XRP on Robinhood Chain is thin.** 9 trades in 15 minutes that morning. The
  two smoke bots placed 128 XRP entry orders in 18 minutes of trying and got one fill ($200). SOL filled its
  $356 in under 4 minutes. An XRP entry can take an hour or more. Spread and cost of crossing, one sample of the
  books at 07:45 (bps of the price, one way):

  | | RH spread | RH taker $400 | Core spread | Core taker $400 |
  |---|---|---|---|---|
  | BTC | 1.2 | 0.6 | 0.4 | 0.2 |
  | ETH | 1.2 | 0.6 | 0.6 | 0.3 |
  | SOL | 2.3 | 1.1 | 0.9 | 0.4 |
  | XRP | 2.6 | 1.3 | 0.8 | 0.4 |

- Each `gap` record now also says what the hedge is worth in dollars (`hedge_usd`, `covered_usd`). With the same
  units on both legs it is a cent or so less whenever Core's price is the lower one (08:00: $706.37 against
  $706.38). Lighter's text counts in dollars; what a cent short means to them is not published. Commit `1f0813e`.

### 9. The real run is on the new code (08:06)

- 08:05:29: `D:\lighter-bot` fast-forwarded to `abf1356` (715 tests pass). The run config got the new example's
  content: three settings changed (`boost.auto.window_h: 48`, `boost.auto.lead: 6`, `funding.settled: true`). The
  old file is kept as `config.dn-lighter-hedge-before-hourly.yaml`. `check` passed.
- 08:05:44: bot process stopped, mid-hour. 08:06:23: the supervisor had it back: "paper run: CONTINUES", same
  position (-0.01506 / +0.01506 BTC), same end (06:38:22 on Fri 18 Dec).
- The rule's direction for BTC: short RH, ahead by 29 of the last 48 hours, so nothing turned. The first hour the
  new code books by itself is 09:00.

### 10. A second paper run to compare: SOL + XRP (08:07)

- `config.dn-lighter-hedge-sx.yaml`, channel `dn-paper-lighter-hedge-sx`, shortcut
  `dn-paper-lighter-hedge-sx.lnk`. Started through Explorer at 08:07:35. **Ends 06:38:47 on Fri 18 Dec.** $250 a
  side, 3x, the hourly rule, both markets start short RH (ahead by 11 and 17 hours).
- Why: on the strict reading SOL and XRP had about twice BTC's boosted hours in the backtest, and their books are
  thinner. This run measures both sides of that on live prices, next to the BTC run.
- Compare them with `python -m lbot.dn --config <file> report` and `python -m lbot.ctl --to <channel> status`
  (`boost h` = boosted / wrong / no gap / flat hours).
- A `STOP` file in `D:\lighter-bot` stops both runs.

## Tooling notes

- `/verify` (gstack) cannot run this repo's tests: it looks for `pytest` on PATH and the repo keeps it in `.venv`.
  In the worktree it also refused to run anything ("these commands are not trusted for
  D:/lighter-bot/.claude/worktrees/overnight"). The switch that skips that check was denied by the app's
  auto-mode, and I left it there: trusting a folder is Jenson's call (`gstack-checks trust`). I ran the repo's own
  test command before every commit instead.
- gstack asked twice to upgrade itself (1.96 to 1.110) and to add skill-routing rules to a project `CLAUDE.md`.
  Both are Jenson's choice. I did neither.

## Not done / for Jenson to decide

- Start at login: nothing restarts the bot after a Windows restart. I did not add a Startup entry (a standing
  change to the machine). With `paper.resume` a manual start through the shortcut continues the run.
- Lid close = sleep is a Windows power setting. I left it alone. While the laptop sleeps nothing trades; the paper
  position is treated as held.
- Who restarted Windows on 9 Dec at 17:38 is not known (the event log names no user).
- Lighter's points Terms (read 11 Dec, rule text only) list as ineligible, among others: "Self-trading or trading
  between commonly controlled accounts", "Operating or controlling multiple accounts to earn additional points",
  "Activity primarily intended to farm points rather than participate in markets", "Using bots, scripts, or
  automated systems to manipulate Program metrics". Jenson has support's answer on two accounts; whether it covers
  these lines is his to judge. Everything here stays paper.
- **Questions only Lighter can answer** (they decide what the boosted-hours count is worth):
  1. What does an hour with no funding gap earn? On BTC that is 7 hours in 10. The bot counts it both ways.
  2. Must the position be held for the whole hour, or at its end, when funding is paid?
  3. Is the hedge compared in units or in dollars, and does a hedge a cent short lose part of the boost?
  4. Do the settled 4-decimal rates decide the gap, or something finer?
  5. The points page says "For both point types, standard-to-standard activity is not rewarded." What does that
     mean for two Standard accounts' points?
- **Which market to run** is the biggest lever I found, and it hangs on question 1. No gap = no boost: SOL and XRP
  beat BTC about two to one. No gap = boosted anyway: BTC wins (97% of hours). The two paper runs will show the
  cost side.
- Ideas I did not build (each changes how orders are placed, so each wants a paper run of its own first):
  - Take the rest of an entry after some minutes of waiting. Crossing both books cost 0.8 bps (BTC) to 1.7 bps
    (XRP) one way at these sizes in the 07:45 sample. The maker entries of the BTC paper runs measured 0.9, 4.3
    and 2.7 bps one way in their three weeks (the 4.3 includes the overfill fault of section 3). My reading, not
    measured: a resting order is filled when the price is moving through it, and the hedge then pays for the move.
    `entry.mode: taker` exists (built for dYdX) but its 40 bps limit is far too wide for these books.
  - Hedge one size step more than the position, so the Core side is never the smaller one in dollars. Only worth it
    if Lighter's answer to question 3 is "dollars, and a cent matters".
  - XRP's best price on Robinhood Chain moved 2 to 6 ticks between one entry order and the next, seconds apart,
    and the order followed every time. A calmer rule for thin books would save requests and keep its place in
    the queue.
