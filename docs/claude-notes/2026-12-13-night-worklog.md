# Work log: night of 13 Dec 2026 (Claude, working alone)

Jenson's request at about 01:30 (UTC+8): "do like just now until you run out of usage". My reading: the same work
as the night before (review, fix, test, improve the Lighter two-account pair; paper only; tested commits go onto
the running paper bots with a mid-hour restart; commit and push without asking), until the 5-hour usage meter is
used up. My own limit on top: keep the weekly meter under about 85%, because the report task of 18 Dec 06:50 needs
usage before the week resets. All times are local (UTC+8).

## Start (01:30)

- Usage: 5-hour limit 3% (resets 02:50), weekly 26% (all models) and 30% (Fable).
- The three paper runs are alive on `5e5fc8d` and were not restarted since 07:05 on 12 Dec (18.4 hours). Warnings
  in that time: the clock skew, the calendar, one direction change (GOOGL, short to long, 18:00 on 12 Dec) and one
  "txflow down / back after 0 s" pair in the stock run. No errors.
- `D:\lighter-bot` is clean at `a18f9e0`, equal to origin.

## 1. A fourth audit, with seven new angles (01:36-02:00)

Seven auditors, each followed by a second reviewer who tries to refute every finding (workflow
`wf_2daca0af-d93`, worktree `.claude\worktrees\aud5`, branch `aud5-dec13`). The angles: the live Lighter adapter
(never run by a paper bot), timing races between the controller's tasks, random crash and restart of the whole
controller, the 18 hours of live journals on the final code, the risk numbers, the accounting under the ledger,
and files, disk, sleep and Windows. 32 findings, each a failing test under `tests/audit_dec13/`; the second
reviewers confirmed all 32 (1 HIGH, 7 MED, 24 LOW after their re-rating). The full list with both reviewers'
reasoning is `tests/audit_dec13/FINDINGS.json` on branch `aud5-dec13` (local).

**The journals came out clean.** For the 18.4 hours on the final code: every settled hour has exactly one funding
record per leg and market and one gap record per market; all 609 funding and gap records of 11 and 12 Dec equal
Lighter's own settled rows; the direction rule replayed from Lighter's data turns GOOGL at exactly the hour the bot
did (lead -7 at 18:00 local) and nowhere else; the ledger equals a recount from the raw records; 31 orders, each
filled in full or cancelled. GOOGL's turn: exit plan at 18:00:35, primary flat at 18:11:48, hedge flat 1.6 s later,
long complete at 18:12:23; net exposure existed eight times for 0.5 to 2.8 s (worst $200 for 0.5 s).

| Id | Rated | What is wrong |
|---|---|---|
| jrnl-1 | MED | One market's one-sided book takes the whole venue down; after 60 min the outage guard flattens the other venue's leg in every market and leaves this venue's legs naked |
| jrnl-2 | LOW | Report's hedge_delay_max_s / median pair every primary fill of a burst with the first later hedge fill, not the one that covered it |
| risk-1 | MED | The deleverage guard reads each market's distance alone, so a leg holding two same-side markets can be liquidated by a joint move smaller than T without any trim |
| risk-2 | LOW | The entry floor projects only the market being entered, so a second same-side market can be added under the joint floor |
| risk-3 | LOW | Paper liquidation distance leaves out the funding that Leg.equity() includes |
| risk-4 | LOW | validate_dn still accepts .inf for legging.tolerance_usd, deleverage.maker_wait_s and deleverage.recheck_s |
| risk-5 | LOW | A restart forgets the realised 1 h move: about 15 minutes later T reads the range seen since the restart |
| risk-6 | LOW | A deleverage trim re-dates the plan, so the next direction turn waits the full min hold (4 h) |
| acct-2 | MED | Paper liquidation distance leaves out the funding the leg has paid or received |
| acct-1 | LOW | Polled-rate funding: an hour that passes while a resumed paper bot is down is never paid |
| acct-3 | LOW | Polled-rate funding: hours slept through are charged once, not once per hour |
| disk-1 | MED | A full disk makes every hedge send raise after the venue took the order: maker hedges pile up, the pair ends over-hedged several times |
| disk-2 | LOW | State files are renamed into place without fsync: a power cut just after a save leaves an empty or NUL-filled state, and the paper run is discarded |
| disk-3 | LOW | A momentary lock on the day file at the 00:00 UTC roll pauses the whole pair until a human types resume |
| disk-4 | LOW | After the wall clock steps back, hedging of a market stays blocked for as long as the step |
| disk-5 | LOW | After the wall clock steps back, the paper run is not saved (fills, funding, ledger) for as long as the step |
| crash-1 | LOW | A leg's rate-limit halt is lifted by any restart, with no `resume` |
| crash-2 | LOW | Testnet/live: an hour noted before a restart is never booked or scored |
| crash-3 | LOW | Testnet/live: a crash loses up to 5 minutes of fills, fees and funding from the ledger |
| crash-4 | LOW | A restart just after Monday 00:00 books the old week's last hour into the new week |
| race-1 | MED | REST reconcile adopts a stale position when two polls in a row each straddle a WebSocket fill |
| race-2 | MED | Reconcile brings back as an 'orphan' an order that filled or was cancelled while the REST read was on its way |
| race-3 | LOW | Reconcile puts back an order size that a WebSocket partial fill reduced during the REST read |
| race-4 | LOW | `kill` landing while the main tick is in an order call: the same tick still places the next market's entry |
| live-1 | HIGH | After error 52002 the hedge venue reads as down for good, so a naked hedge is never reduced |
| live-2 | MED | A maker hedge whose 'filled' status arrives before its position is hedged a second time |
| live-3 | LOW | A partial fill of a resting maker hedge cancels the remaining part |
| live-4 | LOW | A hedge filled in two trades books only the first trade's legging cost |
| live-5 | LOW | A REST poll is ignored once even while the account socket is down |
| live-6 | LOW | One failed REST poll is enough to mark the hedge venue down |
| live-7 | LOW | reconcile() cancels an orphan that has no client index as order 0 |
| live-8 | LOW | A refused leverage batch is logged as set and its nonces are counted |

Not written as tests, noted by the auditors: an IOC fills nothing on a one-sided paper book even when the side it
takes exists (stricter than the venue); the hour paid at Monday 00:00 UTC is booked into the old week's funding but
its cash lands in the new week's P&L (under a cent a week); the 1 s spacing between two hedges of a burst adds about
0.5 s of exposure (kept on purpose until Lighter's message order is known).

## 2. Five items left open on 12 Dec (01:40-02:20)

One engineer, one reviewer (two problems in the loss-check item, both repaired), my own reading of the 452-line
diff. Commit `32e3496`, 1,259 tests pass. On the bots since 03:19 (section 5).

- Paper: an order on a book with one side empty is measured at once (it used to wait, taking no trade, until both
  sides were back). During a resync it still waits.
- Paper: an order and its cancel or Modify that land at the same instant are handled in the order sent (an IOC
  executes; a crossing post-only order is refused before its Modify).
- The trim under a halt sends nothing under a rate halt or while the primary venue or book is down.
- The pending daily-loss check and the one carried over 00:00 UTC are saved; a halt already taken is not taken twice.
- Supervisor: a bot that keeps exiting within 2 minutes of its start is retried after 60, 120, then 300 s. The
  three supervisors running now keep their old code until their next start.
- Judged not a fault: super-3 (starting the shortcut again after a run's saved end opens a new run: that is what
  starting it then means).

## 3. Fixes for the fourth audit (02:05-03:12)

Two lanes in their own worktrees, each: engineers, an independent reviewer, a repair pass, then my own reading of
the whole diff (461 and 947 lines).

**Live adapter** (`8c1133b`; worktree `fix-l`; never run by a paper bot): live-1 to live-8, race-1 to race-3.
- An account that answers 52002 keeps its reduce-only orders and its cancels going; only new risk is refused
  (`fatal-reduce-only`), and the pair shows the entry blocker `reduce-only`. Before, the hedge venue read as down
  for good and a naked hedge was never reduced (the one HIGH of the round).
- Fills are followed trade by trade, so a `filled` status that arrives before its position is not hedged twice, a
  partial fill no longer cancels the rest, and a hedge filled in two trades books both.
- The REST reconcile never overrules a socket that moved during the read; it wins after two quiet disagreeing
  polls. One failed poll no longer marks the venue down (three retries, 7 s apart).
- The reviewer found two MED problems in the new trade path (an order dropped when REST already showed the fill; a
  fill during a shrinking Modify): both repaired.
- Still to confirm on the real venue before any live use: the order of Lighter's account messages, and whether
  reduce-only orders are accepted under 52002.

**Controller, saved state, accounting** (`c9979b1`; worktree `fix-c`): the other 21 findings.
- jrnl-1: a one-sided book in one market is that market's problem only; the venue is down only without a
  connection, with a silent feed, stale account data, or a book that is missing or resyncing.
- risk-1, risk-2: a leg with two markets is also judged by its joint distance to liquidation, (equity -
  maintenance) / the leg's whole notional, in the deleverage guard, the trim size and the entry floor. With one
  market the numbers are unchanged. The running pairs read 34 to 37% jointly against a threshold of 3%.
- acct-2, risk-3: the paper liquidation distance includes the funding paid or received.
- disk-1: the journal never raises. On a full disk lines are dropped and counted, new entries are refused
  (`journal-down`, which also cancels a resting entry) until a write works again; exits, hedges, trims and flatten
  go on.
- race-4: `kill`, `pause` and `flatten` reach the legs' gates at once.
- crash-1, risk-5, risk-6: a rate-limit halt, the last hour's price range and a separate "trimmed at" date are
  saved; a deleverage trim no longer delays the next direction turn by the min hold.
- disk-2 to disk-5: one `atomic_write` (flush, fsync, rename with three tries) for the state, day and tuning
  files; a wall clock that steps back no longer blocks hedging or the saves. A backward step while a leg is naked
  cuts the excess at once (the engineer's choice, kept: how long it was naked is then unknown).
- risk-4: bounded ranges for three knobs (inf and NaN fail). The three running configs load unchanged.
- crash-2 to crash-4, acct-1, acct-3, jrnl-2: testnet/live keep a noted funding hour over a restart and save
  within 2 s of a fill; the ended week stays in the state file until its last hour is booked; polled-rate funding
  (not used by the running pairs) books slept hours; the report pairs each primary fill with the hedge that covered
  it.
- The reviewer's verdict: ship (one stray whitespace edit, removed). Two older tests were changed to the new
  behaviour: `test_entries_stop_at_the_liquidation_headroom` (joint floor) and
  `test_an_ordinary_trim_still_lowers_the_plan` (the plan's date is kept).

## 4. The paper fill model against a recording of the real feed (02:23-03:10)

Two agents: one recorded public book and trade messages and replayed them through the real paper exchange; the
second re-derived every number from the raw recording (workflow `wf_020a3c09-ad4`). This closes the open item
"in-flight queue cuts are reasoned, not measured".

**Result: the paper model is never too easy on this recording.**

Recording: 600 s from 02:23 local on Sunday (a quiet weekend night), BTC on Lighter Core, BTC and SOL on the
Robinhood chain; 28,720 raw messages; no reconnect, no rate limit. Files and scripts: the session's scratch folder (`aud5/rec/run1`, not in the repo); both reports: `tests/audit_dec13/RECORDING.json` on `aud5-dec13`.

- Replay through the real feed parser and `DnPaperExchange`: 2,400 synthetic post-only orders at the touch, 60 s
  each. 1,510 paper fills: **0 too early, 0 impossible**. The second analyst checked every fill in venue time
  without the first one's oracle: the print that filled always executed after the order rested (+3 ms at least).
  97% of first fills come from a trade through our price.
- Measured facts about the feed: the trade print arrives BEFORE the book update that shows it (99.6% on Core, 100%
  on RH, median 27 ms; never more than 72 ms the other way); book updates are 50 ms net batches, chained by nonce
  with no gap in 26,476; a trade's `timestamp` is its block's time, 38 to 64 ms (up to 512 ms) before its own
  `transaction_time`; 96% to 99.9% of the size leaving the touch leaves without a print (cancels).
- This laptop's clock was 0.353 s behind the venue (steady within 3 ms), not 1.2 s as on 12 Dec.
- Where paper is stricter than the venue (all LOW, none changed tonight; a change in the middle of the week would
  make the three runs' numbers less comparable again):
  - rec-1: a level drop without a print becomes a 2 s queue cut that can swallow the next real trade at our price
    (the model allowed for book-first order; the feed is print-first). Fix later: match cuts to prints by nonce.
  - rec-2: the "trade before the order rested" check uses the block time; use `transaction_time`.
  - rec-3: cancels are assumed to sit behind us (the documented conservative bound).
  - rec-5: `paper.eat_s` 30 s; the touch comes back in under 1 s (median) but mostly at a better price.
- One thing in the flattering direction, unverified: rec-4. Liquidations are listed only under
  `liquidation_trades`, which the feed does not read (50 of them, $295k, in the Core snapshot just before the
  recording; none during it). If live updates carry them there, paper misses those (adverse) maker fills. To settle:
  record through a volatile hour and look for non-empty `liquidation_trades` in update messages.

## 5. On the bots at 03:19

- `overnight-fixes` = `c9979b1` (`32e3496`, `8c1133b`, then the core lane cherry-picked from `fix-c`; two conflicts
  in `delta_neutral.py`, both resolved by keeping both sides). Full suite: 1,338 passed, 13 skipped, 12 xfailed.
- Before the restart: a dry run with copies of the three real state files (the reviewer's `restart_sim.py`: load,
  120 ticks offline, save, load again): no safety event, no turn, no position moved, reload identical. Run keys
  equal; the resume check says "continue" for all three.
- `D:\lighter-bot` fast-forwarded to `c9979b1`; the three bots stopped at 03:19:04 and brought back by their
  supervisors: BTC "CONTINUES after 56 s down", SOL+XRP 49 s, GOOGL+NVDA 44 s. Positions equal and opposite, no
  error. The threshold T reads its default 3.0% for the first hour after this restart (the old state files held no
  price range; from now on a restart keeps it). Pushed at 03:21.

## 6. Check of tonight's change and a fifth audit (03:23-04:05)

Workflow `wf_ae26e153-5a5`, worktree `aud6` (branch `aud6-dec13`, at `c9979b1`), tests under `tests/audit_dec13b/`.
Three reviewers of the merged change and three new angles, each finding checked by a second reviewer. Nothing that
loses money was found, but three gaps that tonight's own change had opened (the first three rows).

| Id | Rated | What is wrong |
|---|---|---|
| csafe-3 | MED | Since a one-sided book no longer takes its venue down (jrnl-1), the urgent deleverage could cut the primary of a market whose hedge book has one side empty: the hedge cannot follow. Needs a leg under 0.6 x T (the runs: 34% against 3%) |
| csafe-2 | LOW | The same root for exits: a primary exit could rest and fill while that market's hedge book is one-sided |
| csafe-1 | LOW | The trim size (risk-1): a small market whose paper distance reads the capped 100% makes the trim about twice as deep as needed |
| cstate-1 | LOW | A state save that fails after a fill is not tried again 2 s later (the next save is up to 60 s away) |
| cstate-2 | LOW | A rate halt restored at a restart is not shown in the log, `ctl status` or `risk` (testnet/live only) |
| cstate-3 | none | A null in `trimmed_at` or an infinite minute in `moves` would cost the saved run. The writer cannot produce either; hardened anyway |
| gap-1 | LOW | After a stop of more than about 172 h the first settled-funding read is too short for the rule's 48 h window |
| gap-2 | LOW | After a flatten and a resume within the min hold, the planner re-opens from flat the direction the hourly rule has left |
| end-1 | LOW | `python -m lbot.dn --config <cfg> report` ignores `--config` and looks in `logs/dn-paper` |
| end-2 | LOW | The shutdown at a run's end writes no final `ledger` record: a finished run's journal trails by up to 5 minutes |
| sim-1 | LOW | A half-second legging moment (seen in a flatten on the recording) raises a "move money between the accounts" alert |
| sim-2 | LOW | The basis average is not saved: every restart blocks entries for 300 s and then centres the band on a fresh average |

**The mutation check** (100 one-hunk mutations of tonight's fixes, each run against the tests): no fault in the
fixes; ten fixes had no test that fails without them (the joint trim size, the choice of maintenance in the joint
distance, "a REST read the socket overtook never wins", the rate halt saved at once, the kill reaching the gates,
`journal-down` as a hard blocker, two clock-step call sites, the judged loss carry, two details of the 52002 rule,
the core paper exchange's funding offset). 14 pin tests written (`test_ctests_*.py`). The five tests changed
tonight were adapted to intended changes, not weakened. Left unpinned and worth a test before live: a REST read
that started before a fill gap aged must not settle it.

**The first Monday week roll and the end of the runs**, rehearsed on copies of the real state files: clean. No
money lost or counted twice across the roll at 08:00 local on 14 Dec, with and without a restart at 08:01; the old
week's last hour goes into the old week. At the end (18 Dec, 06:38:22 / :30 / :47 local) each bot logs "requested
run length reached", leaves its positions open and hedged, writes `summary.md` and the state, exits 0, and its
supervisor exits; a later start does not resume the finished run.

**The whole controller on the recorded real messages** (BTC, RH primary and Core hedge, about 45 replays with a
kill and resume, a flatten, a direction change, crashes with restarts, a 10 s feed gap): no exception, no failed
stage, the hedge equal to minus the primary after every episode, no order while paused, never above the planned
size, the ledger equal to a recount, equity equal across every restart, at most 33 requests a minute on the primary
and 7 on the hedge (budget 60). Measured on those real books: the full BTC entry ($712) took 127 s after the 300 s
warm-up, in 5 maker fills with 36 reprices; hedges all filled at the first try; legging cost $0.017; five naked
moments of 0.48 to 0.64 s, up to $200.

**The hourly direction rule against history** (settled funding of 11 Jul to 11 Dec 2026, five markets): the
controller, an independent 20-line version of the rule and `tools/dn_gap_backtest.py` agree hour by hour; the live
runs' two turns (NVDA at 04:00 on 12 Dec, lead -8; GOOGL at 18:00 on 12 Dec, lead -7) are the rule's; the ledgers'
boosted / wrong / no-gap hours equal a recount (BTC 15/8/20, SOL+XRP 28/14/44, stocks 7/32/45 at the time).
Numbers for the reader, not advice: the rule turns 0.5 to 0.9 times a week per market; it holds the boosted side
32 to 49% of all hours (hindsight: 43 to 58%; 42 to 57% of hours have no gap at all); a turn on the live paper
runs cost about 2 bps of the position ($0.07 on $335) and took 3 to 12 minutes, hedged throughout.

Noted, not changed: six wall-clock comparisons that the clock-step fix did not convert (all need a backward step of
minutes); a held market with a one-sided book counts as zero in the leverage caps (needs the same market one-sided
on both venues); the entry floor for a market not yet held uses the configured maintenance, the guard the venue's
(live only); live Lighter keeps the old liquidation price when a message reports 0 (confirm before live).
