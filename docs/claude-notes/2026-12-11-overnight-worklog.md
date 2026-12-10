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

## Tooling notes

- `/verify` (gstack) cannot run this repo's tests: it looks for `pytest` on PATH and the repo keeps it in `.venv`.
  I ran the repo's own command each time before committing.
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
