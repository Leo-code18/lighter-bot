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

## Resources

Recorder at below-normal priority (about 50 MB). Daily replay (about 100 MB) at normal priority but capped at half a core by the job itself, one job at a time: a below-normal job was measured to get only 3 to 30% of a core on this busy machine (a 4 h bootstrap fit had used 34 CPU-seconds after 47 minutes), which cannot keep up with the data. The live bot keeps its room either way. Kill switch:
create `logs/orderflow-days/STOP-SUPERVISOR` (the recorder ends cleanly; a running analysis finishes on its own).
