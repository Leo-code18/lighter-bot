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

## Not done / for Jenson to decide

- Start at login: nothing restarts the bot after a Windows restart. I did not add a Startup entry (a standing
  change to the machine). With `paper.resume` a manual start through the shortcut continues the run.
- Lid close = sleep is a Windows power setting. I left it alone. While the laptop sleeps nothing trades; the paper
  position is treated as held.
