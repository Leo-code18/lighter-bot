# Pre-registration: does the order-flow quote skew pay? (written 27 Oct 2026, before any of the test data exists)

The 4.2 h sample of 26 Oct generated the lead (`research/orderflow-report.md` section 5) and is NOT part of this test.
The test data is everything recorded from 27 Oct on, replayed one UTC day at a time with a model fitted on the day before,
so every number is out of sample. Public data only; paper replay only.

## Hypothesis

H1: leaning and pulling Lighter-RH maker quotes on the order-flow alpha raises paper P&L, through lower adverse selection.

## Fixed in advance (nothing below is tuned during the test)

| Item | Value |
|---|---|
| Replay | the bot's own `Engine` + `PaperExchange` via `tools/orderflow_mmsim.py`, 200 ms ticks, 300 ms place/cancel, BTC/ETH/SOL, $500 account, defaults of `lbot/config.py` |
| Alpha | ridge on 8 features (top-of-book, 5- and 25-level imbalance, microprice, 5 s trade-flow imbalance, Binance top imbalance, microprice, 1 s return) -> Lighter mid return over the next 5 s; fitted on the previous recorded segment only |
| Primary variant | `w2_all_g1+shift1_pull95` against `w2_all_g1` (half-spread 2 bps, min edge 1 bps, `all` guards, 1 s batches); shift k = 1.0, pull when |alpha| >= the 95th percentile of the training |alpha| |
| Secondary variants | `w2_all_g1+pull95`, `w2_all_g1+shift1` |
| Not run daily | the `w3_all_g1` variants (exploratory in the first report; dropped from the daily runs to save CPU, they never entered the decision) |
| Primary metric | change in P&L, $/day, variant minus base, paired by 10-minute blocks, pooled over all full out-of-sample days; 95% block-bootstrap CI (2,000 resamples) |
| Secondary metrics | change in 5 s mark-out (bps); fill-level IC of (side x alpha) against the 5 s mark-out; daily out-of-sample IC of the alpha; number of days with a positive primary change |

## Decision rules, checked after each completed day

- **Proved** (-> implement as an optional, default-off feature in `lbot`, with tests, and paper-run it A/B): at least 3 full out-of-sample days AND the primary CI lower bound is above 0 AND the change in 5 s mark-out CI lower bound is above 0. Because the result is looked at every day, any look before day 7 uses a 99% CI; the final look uses 95%.
- **Killed** (-> write the kill verdict and stop): at 7 days of data the primary 95% CI still includes 0 or is below it; or earlier if the 99% CI upper bound is below 0 after at least 3 days.
- Otherwise keep collecting, until day 7.

A day is "full" if at least 18 h of it was recorded. Recorder gaps (laptop sleep, restarts) are skipped by the replay and counted.

## Deviations log (each one decided on data completeness, never on a result)

- **29 Oct 2026, day 2 (28 Oct UTC) replayed twice.** The recorder and supervisor were killed at 19:15 SGT (cause unknown) and relaunched at 22:34 SGT. The kill left a gzip member without its trailer, and the reader (`gzip.open`) stopped there and never saw the 9.4 h appended after it: the first run covered 11.25 h of about 20.7 h recorded (it had also seen only 3.45 M of 7.91 M Binance lines). The first run's file is kept as `research/daily-superseded/2026-10-28-partial-11.25h.json`; it showed a small positive primary change (+$0.38 over 11.25 h on w2, 734 vs 1148 fills) and is NOT pooled. The reader now locates every gzip member by its header and reads each separately (`tools/orderflow_data.py`); it matches the old reader line for line on a clean file (27 Oct: 7,410,665 lines both ways). Day 2 was re-run in full with the same model input; only the day-2 file and the model fitted on it changed. The day-1 file is unaffected. The same rule applies to any later gap: a day is replayed on all the data that was recorded, whatever the outcome.

- **30 Oct 2026, "hours" in the accumulation.** The day file's `hours` is the span from the first to the last sample, outages included, so the "full day (18 h)" test and the $/day columns overstated the time replayed on a day with a recorder outage (28 Oct: span 24.0 h, replayed 20.6 h). `orderflow_accum.py` now uses time replayed (ticks per engine x 200 ms). Both days so far are full either way (27 Oct 18.4 h, 28 Oct 20.6 h); the pooled P&L-change interval never used hours (it is a mean over the 10-minute blocks that exist x 144), so the decision statistics are unchanged.

- **5 Nov 2026, final look.** The supervisor stopped at its deadline (3 Nov 06:22 UTC), leaving a 6.4 h partial day (3 Nov), which is pooled like any other day (all recorded data is replayed). Pooled: 8 day files, 160.1 h, 95% interval as the rule says. The tool returns PROVED with a P&L lower bound of +0.01 $/day; this depends on the hard-coded bootstrap seed (3) and on including the partial day, which the pre-registration left open. Sensitivity and the full reading are in `research/orderflow-skew-final.md`. The rule and its inputs were not changed.

## Resources

Recorder at below-normal priority (about 50 MB). Daily replay (about 100 MB) at normal priority but capped at half a core by the job itself, one job at a time: a below-normal job was measured to get only 3 to 30% of a core on this busy machine (a 4 h bootstrap fit had used 34 CPU-seconds after 47 minutes), which cannot keep up with the data. The live bot keeps its room either way. Kill switch:
create `logs/orderflow-days/STOP-SUPERVISOR` (the recorder ends cleanly; a running analysis finishes on its own).
