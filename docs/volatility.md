# Volatility guard: history, backtest, decision (25 Oct 2026)

`lbot/volguard.py` is in the shared core: the market maker's engine calls it, and so can the delta-neutral pair.

**Bottom line.**
- On the data we have, no blackout mode showed a cost-per-volume gain. The one mode that did anything (a live filter at the 99th percentile) moved cost by an amount indistinguishable from zero.
- So the three modes that cost volume ship OFF, each one config line from ON.
- The live filter runs in shadow by default: it journals every trip without blocking, so every run collects evidence.
- A paper A/B across the 3-10 Nov events (`config.volguard-ab.example.yaml`), with the decision rule fixed in advance (§3), decides the modes our data could not test.
- The pre-event advice for the pair bot is ON. The pair bot applies it (delta-neutral commit e8d30b1: no new risk above leverage ×0.5, trims start at the ADL threshold ×0.75).

An independent Sonnet audit (§6) found 1 HIGH, 4 MED and 8 LOW issues; all are fixed or stated below.

## 1. History: 6 months of 1-minute candles

Source: Binance USDT-perp candles (the bot's own reference price), 25 Apr - 25 Oct 2026, 263,519 minutes per coin. Fetched with `tools/fetch_klines.py`; analysed by `tools/vol_history.py`, which writes `data/vol_profile.json`.

| Coin | 1-min vol bps | 1-min range bps: p50 / p90 / p99 / p99.9 | 1-min move bps: p50 / p90 / p99 / p99.9 |
|---|---|---|---|
| BTC | 5.3 | 4.1 / 11.3 / 26.3 / 51.3 | 2.2 / 7.5 / 18.9 / 37.4 |
| ETH | 7.1 | 5.7 / 15.1 / 36.6 / 74.0 | 2.8 / 9.7 / 24.8 / 52.7 |
| SOL | 8.4 | 7.7 / 18.6 / 40.9 / 82.5 | 3.8 / 12.0 / 28.9 / 57.7 |

**Windows ranked.** "Vol ratio": 1.0 = an average minute. "USD volume share" is the share of Binance's traded dollar volume in that window.

| Window | Vol ratio BTC / ETH / SOL | Time share | USD volume share BTC / ETH / SOL | Worse than average? |
|---|---|---|---|---|
| US equity open, 09:30-10:00 ET (weekdays) | 1.96 / 1.86 / 1.66 | 1.5% | 5.1 / 4.6 / 3.7% | **Yes, the worst recurring window** |
| US open hour, 09:30-10:30 ET | 1.88 / 1.78 / 1.65 | 3.0% | 9.6 / 8.6 / 7.2% | Yes |
| US data slot, 08:30-09:00 ET | 1.46 / 1.43 / 1.38 | 1.5% | 3.1 / 2.9 / 2.5% | Yes (CPI/NFP days included) |
| US close, 15:45-16:15 ET | 1.01 / 0.99 / 1.05 | 1.5% | 1.4 / 1.3 / 1.5% | No |
| 00:00 UTC +-15 min | 0.85 / 0.85 / 0.89 | 2.1% | 1.5 / 1.6 / 1.8% | No: calmer |
| Funding 00/08/16 UTC +-5 min | 0.94 / 0.91 / 0.97 | 2.1% | 2.4 / 2.3 / 2.3% | No |
| Every hour :58-:02 UTC (hourly funding marks) | 0.98 / 0.97 / 1.00 | 6.7% | 7.2 / 6.8 / 7.0% | No |
| Weekend (Sat-Sun UTC) | 0.70 / 0.79 / 0.88 | 29% | 15 / 18 / 21% | No: calmer |
| Weekdays | 1.10 / 1.07 / 1.04 | 71% | 85 / 82 / 79% | Slightly |

BTC by UTC hour: weekdays peak 13:00-16:00 UTC (1.6-1.8), which is the US morning. Weekends are calm except Sunday evening, 21:00-23:00 UTC (up to 1.2).

**Scheduled events.** Each event window is compared with the same ET clock window on the 20 previous event-free weekdays. Only days with data count, and events with fewer than 10 such days are dropped. Windows are -30/+30 min; FOMC is -30/+90 min.

| Event | n (6 months) | Vol ratio, median BTC / ETH / SOL | Vol ratio, max | Median largest 1-min move, bps |
|---|---|---|---|---|
| FOMC | 3 | 2.49 / 2.31 / 2.13 | 2.52 / 2.41 / 2.36 | 48 / 59 / 69 |
| CPI | 6 | 1.90 / 1.88 / 1.91 | 2.92 / 2.95 / 3.12 | 72 / 80 / 95 |
| NFP | 5 | 1.43 / 1.49 / 1.20 | 3.89 / 4.86 / 3.99 | 40 / 48 / 43 |

The largest 1-minute moves at events are near or above each coin's 99.9th percentile. Event minutes are the tail. All event windows together hold 1.4-1.8% of USD volume.

**Calendar** (`data/events.yaml`; times ET, converted with daylight saving; dates from federalreserve.gov and bls.gov/schedule/2026, checked by the audit):

| Kind | Remaining 2026 dates | Blackout |
|---|---|---|
| FOMC (statement 14:00 ET) | 28 Oct, 9 Dec | -30 / +90 min |
| CPI (08:30 ET) | 10 Nov, 10 Dec | -30 / +30 min |
| NFP (08:30 ET) | 6 Nov, 4 Dec | -30 / +30 min |
| US election night | 3 Nov 18:00 to 4 Nov 06:00 ET | the whole span |

The calendar ends on 10 Dec. After that, event blackouts and pair advice do nothing, and the bot warns at start. Add 2027 dates before then.

## 2. Backtest: replay of the paper journals in backtest-data/

`tools/volguard_backtest.py` takes the Lighter-RH (11 variants, 3 h) and TxFlow (5 variants, 2.5 h) paper runs of 25 Oct and removes the fills that happened while a mode would have blocked. Each fill is valued two ways:
- at its own 30 s mark-out on the venue, minus fees: adverse selection;
- at a 5-minute mark-out: its fair price moved on by Binance over the next 5 minutes, which includes inventory drift.

The live filter is judged on that day's 1-minute candles, either from the END of an exceeding minute (no credit for that minute) or from its START (as if caught at once). The 95% interval comes from resampling 5-minute blocks of time, because all variants share one feed.

| Venue (all variants) | Mode | Fills | Volume kept | Cost per $1M, 30 s | Change, 95% interval | Cost per $1M, 5 min | Verdict |
|---|---|---|---|---|---|---|---|
| Lighter-RH | none | 1,600 | 100% | 40 | - | 105 | baseline |
| Lighter-RH | live p99, calm 2 / 5 / 10 min | 1,583 / 1,575 / 1,556 | 99 / 98 / 97% | 44 / 44 / 44 | [0, +14] | 107 / 108 / 105 | no evidence either way |
| Lighter-RH | live p99, calm 5 min, from minute start | 1,561 | 98% | 40 | [0, +3] | 101 | no evidence either way |
| Lighter-RH | live p99.9 (either timing) | 1,600 | 100% | 40 | - | 105 | never triggered |
| Lighter-RH | scheduled (events + US open + US data windows) | 1,600 | 100% | 40 | - | 105 | never active: Sunday 08-11 UTC |
| TxFlow | none | 66 | 100% | 175 | - | 668 | baseline |
| TxFlow | live p99, calm 2 / 5 / 10 min | 61 | 91% | 207 | [0, +109] | 688 | no evidence either way |
| TxFlow | live p99, from minute start | 59 | 89% | 203 | [0, +100] | 652 | no evidence either way |
| TxFlow | live p99.9 / scheduled | 66 | 100% | 175 | - | 668 | never triggered |

Selected variants (P&L and costs per day):

| Venue | Variant | Mode | Fills | $ volume/day | Fees $/day | 30 s mark-out P&L $/day | Cost per $1M, 30 s / 5 min |
|---|---|---|---|---|---|---|---|
| Lighter-RH | w3 | none | 188 | 129,595 | 0.00 | -1.76 | 14 / 149 |
| Lighter-RH | w3 | live p99, 5 min | 183 | 125,913 | 0.00 | -2.60 | 21 / 164 |
| Lighter-RH | w5_all_g1 | none | 29 | 20,097 | 0.00 | +1.02 | -51 / 391 |
| TxFlow | tx_w3 | none | 36 | 28,206 | 4.23 | -4.39 | 156 / 645 |
| TxFlow | tx_w3 | live p99, 5 min | 35 | 27,201 | 4.08 | -4.49 | 165 / 619 |
| TxFlow | tx_w5 | none | 11 | 9,247 | 1.39 | -0.63 | 68 / 1,118 |

The 5-minute figures sit close to the realized P&L per $1M volume in docs/report.md §2 (-67 to -146 on Lighter-RH). The 30 s figures leave inventory drift out.

**Why the replay cannot settle it.**
- The replay window (Sunday 08:16-11:23 UTC) contained exactly one minute above the 99th percentile (ETH, 11:00 UTC). Every fill a p99 filter removed comes from that one episode.
- No minute above the 99.9th percentile occurred, and no scheduled event or US-open window fell in the window.
- Adverse selection by volatility at fill time:

| Venue | 1-min range of the previous minute | Fills | Mean 30 s mark-out bps |
|---|---|---|---|
| Lighter-RH | < p50 / p50-p90 / p90-p99 / > p99 | 667 / 670 / 215 / 0 | -0.57 / -0.41 / +0.22 / - |
| TxFlow | < p50 / p50-p90 / p90-p99 / > p99 | 25 / 23 / 16 / 0 | -1.62 / -0.36 / +1.57 / - |

The audit showed this gradient is not reliable: its interval spans zero, and bucketing by the fill's own minute flips the sign. So it says nothing either way about busy minutes. The regime a guard is meant for (> p99: events, crashes) is absent from the data.

**Cost of the scheduled modes, from the history:**

| Mode | Time blocked | Share of USD volume blocked |
|---|---|---|
| Event blackouts over 6 months | 20 h of 4,392 h | 1.4-1.8% |
| Daily US-open hour | 3% | 7-9.5% |
| The 3-10 Nov A/B week (election night 12 h, NFP, CPI) | 14 h of 168 h | more than usual |

## 3. Decision (defaults in `lbot/volguard.py`, config `volguard`)

| Mode | Default | Why |
|---|---|---|
| (a) Event blackouts: FOMC -30/+90, CPI and NFP ±30, election night | **OFF** (`volguard.events.enabled`) | Not testable on the paper data (no events), so it does not pass "ON only where it improves cost per $ volume". The A/B decides |
| (a) Hour-of-day windows: US open 09:30-10:30 ET, US data 08:25-09:00 ET | **OFF** (`volguard.windows.enabled`; that one line is enough, the list is built in) | 1.4-1.9x vol but 7-12% of volume; no measured gain |
| (b) Live 1-minute filter: p99.9 per coin, calm 5 min | **OFF**, shadow ON (`volguard.live.enabled` / `shadow`) | At p99, no evidence either way; at p99.9, never triggered. Shadow trips are journaled (`kind: volguard`) in every run |
| (c) Pair advice ahead of events: from 120 min before an event's blackout start to its end; leverage ×0.5, auto-deleverage starts earlier (a distance threshold D becomes D / 0.75, a leverage threshold L becomes L × 0.75) | **ON**, applied by the pair bot (`lbot/strategies/delta_neutral.py`, commit e8d30b1) | Costs no volume, closes nothing |
| Existing positions | Never closed by the guard | While ONLY the guard blocks a market, its quotes come down except one post-only, reduce-only order on the side that shrinks the position. So inventory is not frozen through a long blackout. Reduce-only exits and the daily-loss halt work as before |

**A/B decision rule, fixed now, before the run.**

Run `config.volguard-ab.example.yaml` (paper, Lighter-RH data, 3 to 10 Nov). Its variants are `vg_off`, `vg_events`, `vg_live999` and `vg_both`. Then:

```bash
.venv\Scripts\python.exe tools\volguard_backtest.py --ab logs\paper --base vg_off
```

This compares each A/B variant with `vg_off` and prints the verdict under the rule below.

A mode becomes ON by default only if all three hold:
1. its 5-minute cost per $1M volume is lower than `vg_off`'s;
2. the 5-minute-block bootstrap 95% interval of the difference excludes zero;
3. it keeps at least 75% of `vg_off`'s volume.

Otherwise it stays OFF. With 3 events the test is underpowered; a "no evidence" result keeps it OFF.

## 4. Interface (shared core; the pair bot calls the same object)

```python
from lbot.volguard import VolGuard
vg = VolGuard.from_cfg(cfg, cfg["_root"], clock=clock, variant=variant)   # config section `volguard`
vg.observe(sym, reference_price, t)   # feed the reference price, at least one sample every few seconds
vg.reasons(sym, now)                  # [] = clear, else "event:CPI", "window:us-open", "vol:range", "vol:jump", "vol:calm"
vg.blocked(sym, now)                  # bool: no new quotes, entries, flips or rebalances while True
vg.scheduled(now)                     # event or window blackout alone, all symbols
vg.pair_advice(now)                   # None, or PairAdvice(event, starts_in_s, leverage_scale, adl_scale): apply it yourself
vg.next_event(now)                    # the next Event(kind, name, at, start, end), UTC epoch seconds
vg.status(now)                        # dict: blackout, live state, current minute's range/move, trip count, next event
vg.on_trip = fn(sym, kind, range_bps, move_bps)   # called once per trip (shadow or enforced)
```

**Live filter semantics.**
- It judges each clock minute like the candles its thresholds come from: the minute's running high-low range, and the move from the previous minute's last price.
- It blocks while a minute exceeds, and then for `calm_min` minutes, so effectively the rest of that minute plus the calm period.
- Markets without thresholds (`volguard.live.by_market`) are not filtered, and the bot warns once.
- If the clock steps back, the minute restarts and an old block can only get shorter.

In the market maker, `Engine._eval_guards` feeds the Binance-based fair price and adds `vg.reasons()` to the market's guard reasons. The risk gate then refuses new non-reduce-only orders.

## 5. Reproduce

```bash
.venv\Scripts\python.exe tools\fetch_klines.py --days 183
```

```bash
.venv\Scripts\python.exe tools\vol_history.py
```

```bash
.venv\Scripts\python.exe tools\volguard_backtest.py
```

The first command fills `data/cache/klines/` (gitignored, about 40 MB). The second prints §1 and writes `data/vol_profile.json`. The third prints §2.

## 6. Independent audit (fresh-context Sonnet, read-only, commit e7bfabf) and fixes

| # | Sev | Finding (condensed) | Fix |
|---|---|---|---|
| F1 | HIGH | Pair advice is ON but no caller applies it | The delta-neutral session wired it (commit e8d30b1). The advice window is documented from the blackout START |
| F2 | MED | "Worse: drop" / "busy minutes were better" rest on one p99 episode; the interval spans 0 | Verdicts now come from a block bootstrap: "no evidence either way" |
| F3 | MED | The 30 s mark-out ignores inventory drift; the replay gave no credit inside the spiking minute | Added the 5-minute mark-out and a from-minute-start (optimistic) variant |
| F4 | MED | The live filter (rolling 60 s window) did not measure what its thresholds (clock-minute candles) measure; the block lasted longer than documented; unknown markets inherited BTC's limits | The filter is now per clock minute and O(1); block = rest of minute + calm (documented); no thresholds means not filtered (warned); shadow mode added |
| F5 | MED | Long blackouts froze inventory between 50% and 90% of the cap; the A/B blackout share was understated | A reduce-only post-only quote stays up on the reducing side during guard-only blocks, and the unwind cancels it first. A/B share stated (14 h of 168 h). Decision rule fixed in advance |
| F6 | LOW | Reason strings with numbers flooded the journal and `guard_secs` | Constant strings; numbers in `status()` and the trip journal |
| F7 | LOW | A missing or expired calendar fails silently | Warning at start when there are no future events; the engine logs the guard's settings at start |
| F8 | LOW | `tzdata` not declared | Added to requirements.txt |
| F9 | LOW | `by_market` and per-variant overrides not validated; `windows.enabled` alone did nothing | Validated (paper variants too); the default window list is built in |
| F10 | LOW | A clock step back lengthened a block; per-tick deque scans | Restart on a backward step; O(1) per sample |
| F11 | LOW | Two cancels for one order in one batch | `Engine.dispatch` sends one cancel per order per batch |
| F12 | LOW | Event study: 1-minute shift, baseline not DST-correct, days without data counted; US-open volume share understated | All fixed (tables above re-run); volume shares now printed |
| F13 | LOW | Mark-out queue processed in fill order, so later 1 s and 5 s mark-outs were dropped (pre-existing) | Heap ordered by due time |
