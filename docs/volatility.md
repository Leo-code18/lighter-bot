# Volatility guard: history, backtest, decision (25 Oct 2026)

`lbot/volguard.py` is in the shared core: the market maker's engine calls it, and so can the delta-neutral pair.

**Bottom line.**
- On the data we have, no blackout mode lowered cost per $ volume. So the three modes that cost volume ship OFF, each one config line from ON.
- The pre-event advice for the pair bot costs no volume and is ON.
- A paper A/B across the 3-10 Nov events (`config.volguard-ab.example.yaml`) will decide the two modes our data could not test.

## 1. History: 6 months of 1-minute candles

Source: Binance USDT-perp candles (the bot's own reference price), 25 Apr - 25 Oct 2026, 263,519 minutes per coin. Fetched with `tools/fetch_klines.py`; analysed by `tools/vol_history.py`, which writes `data/vol_profile.json`.

| Coin | 1-min vol bps | 1-min range bps: p50 / p90 / p99 / p99.9 | 1-min move bps: p50 / p90 / p99 / p99.9 |
|---|---|---|---|
| BTC | 5.3 | 4.1 / 11.3 / 26.3 / 51.3 | 2.2 / 7.5 / 18.9 / 37.4 |
| ETH | 7.1 | 5.7 / 15.1 / 36.6 / 74.0 | 2.8 / 9.7 / 24.8 / 52.7 |
| SOL | 8.4 | 7.7 / 18.6 / 40.9 / 82.5 | 3.8 / 12.0 / 28.9 / 57.7 |

**Windows ranked** ("vol ratio": 1.0 = an average minute).

| Window | BTC | ETH | SOL | Worse than average? |
|---|---|---|---|---|
| US equity open, 09:30-10:00 ET (weekdays) | 1.96 | 1.86 | 1.66 | **Yes, the worst recurring window** |
| US open hour, 09:30-10:30 ET | 1.88 | 1.78 | 1.65 | Yes |
| US data slot, 08:30-09:00 ET | 1.46 | 1.43 | 1.38 | Yes (CPI/NFP days included) |
| US close, 15:45-16:15 ET | 1.01 | 0.99 | 1.05 | No |
| 00:00 UTC +-15 min | 0.85 | 0.85 | 0.89 | No: calmer |
| Funding 00/08/16 UTC +-5 min | 0.94 | 0.91 | 0.97 | No |
| Every hour :58-:02 UTC (hourly funding marks) | 0.98 | 0.97 | 1.00 | No |
| Weekend (Sat-Sun UTC) | 0.70 | 0.79 | 0.88 | No: calmer |
| Weekdays | 1.10 | 1.07 | 1.04 | Slightly |

BTC by UTC hour: weekdays peak 13:00-16:00 UTC (1.6-1.8), which is the US morning. Weekends are calm except Sunday evening, 21:00-23:00 UTC (up to 1.2).

**Scheduled events.** Each event window is compared with the same clock window on the 20 previous event-free weekdays. Windows are -30/+30 min; FOMC is -30/+90 min.

| Event | n (6 months) | Vol ratio, median BTC / ETH / SOL | Vol ratio, max | Median largest 1-min move, bps |
|---|---|---|---|---|
| FOMC | 4 | 2.47 / 2.33 / 2.22 | 2.81 / 3.06 / 3.00 | 57 / 60 / 74 |
| CPI | 6 | 1.93 / 1.88 / 1.91 | 2.89 / 2.99 / 3.10 | 72 / 80 / 95 |
| NFP | 6 | 1.33 / 1.44 / 1.18 | 3.88 / 4.86 / 4.03 | 35 / 45 / 40 |

The largest 1-minute moves at CPI and FOMC are above each coin's 99.9th percentile. Event minutes are the tail.

**Calendar** (`data/events.yaml`; times ET, converted with daylight saving):

| Kind | Remaining 2026 dates | Blackout |
|---|---|---|
| FOMC (statement 14:00 ET) | 28 Oct, 9 Dec | -30 / +90 min |
| CPI (08:30 ET) | 10 Nov, 10 Dec | -30 / +30 min |
| NFP (08:30 ET) | 6 Nov, 4 Dec | -30 / +30 min |
| US election night | 3 Nov 18:00 to 4 Nov 06:00 ET | the whole span |

## 2. Backtest: replay of the paper journals in backtest-data/

`tools/volguard_backtest.py` takes the Lighter-RH (11 variants, 3 h) and TxFlow (5 variants, 2.5 h) paper runs of 25 Oct and removes the fills that happened while a mode would have blocked. The live filter is judged on that day's 1-minute candles. Each fill is valued at its own 30 s mark-out on the venue, minus fees: "mark-out P&L", which is adverse selection without inventory drift.

| Venue (all variants) | Mode | Fills | Volume kept | Cost per $1M volume (none → mode) | Verdict |
|---|---|---|---|---|---|
| Lighter-RH | none | 1,600 | 100% | 40 | baseline |
| Lighter-RH | live filter at p99, calm 2 / 5 / 10 min | 1,583 / 1,575 / 1,556 | 99 / 98 / 97% | 40 → 44 | worse: drop |
| Lighter-RH | live filter at p99.9, calm 5 min | 1,600 | 100% | 40 → 40 | never triggered |
| Lighter-RH | scheduled (events + US open + US data windows) | 1,600 | 100% | 40 → 40 | never active: Sunday 08-11 UTC |
| TxFlow | none | 66 | 100% | 175 | baseline |
| TxFlow | live filter at p99, calm 2 / 5 / 10 min | 61 | 91% | 175 → 207 | worse: drop |
| TxFlow | live filter at p99.9 / scheduled | 66 | 100% | 175 → 175 | never triggered |

Selected variants (P&L and costs per day):

| Venue | Variant | Mode | Fills | $ volume/day | Fees $/day | Mark-out P&L $/day | Cost per $1M | Mean 30 s mark-out bps |
|---|---|---|---|---|---|---|---|---|
| Lighter-RH | w3 | none | 188 | 129,595 | 0.00 | -1.76 | 14 | -0.20 |
| Lighter-RH | w3 | live p99, 5 min | 183 | 125,913 | 0.00 | -2.60 | 21 | -0.27 |
| Lighter-RH | w5_all_g1 | none / live p99 | 29 | 20,097 | 0.00 | +1.02 | -51 | +0.70 |
| TxFlow | tx_w3 | none | 36 | 28,206 | 4.23 | -4.39 | 156 | -0.42 |
| TxFlow | tx_w3 | live p99, 5 min | 35 | 27,201 | 4.08 | -4.49 | 165 | -0.51 |
| TxFlow | tx_w5 | none | 11 | 9,247 | 1.39 | -0.63 | 68 | +0.55 |
| TxFlow | tx_w5 | live p99, 5 min | 10 | 8,264 | 1.24 | -0.52 | 63 | +0.56 |

The w3 lines show cost per $1M of 14 and 21, while §1 of the report shows P&L per $1M volume of -125 for the same w3 run. The difference is inventory drift, which the 30 s mark-out leaves out by design.

**Why a guard did not help here: adverse selection by market volatility at fill time.** Each fill is bucketed by the previous minute's 1-min range, against that coin's 6-month percentiles:

| Venue | 1-min range bucket | Fills | Mean 30 s mark-out bps |
|---|---|---|---|
| Lighter-RH | < p50 | 667 | -0.57 |
| Lighter-RH | p50-p90 | 670 | -0.41 |
| Lighter-RH | p90-p99 | 215 | **+0.22** |
| Lighter-RH | > p99 | 0 | - |
| TxFlow | < p50 / p50-p90 / p90-p99 | 25 / 23 / 16 | -1.62 / -0.36 / +1.57 |

Up to the 99th percentile, the busier minutes were the better ones for us: wider effective spread, and our own fast pulls and post-fill widening already at work. So a filter at p99 removes good fills. The minutes where a guard should pay are the tail (> p99: events, crashes), and the paper data has none of them.

**Cost of the scheduled modes, from the history.**
- Event blackouts cover 20 h of 4,392 h in 6 months (0.5% of the time), about 1% of volume at twice the activity.
- A daily US-open hour would cover about 3% of the time and about 6% of volume. Up to p99, it is exactly the kind of minute that paid.

## 3. Decision (defaults in `lbot/volguard.py`, config `volguard`)

| Mode | Default | Why |
|---|---|---|
| (a) Event blackouts: FOMC -30/+90, CPI and NFP ±30, election night | **OFF** (`volguard.events.enabled`) | Not testable on the paper data (no events), so it does not pass the rule "ON only where it improves cost per $ volume". It costs only about 1% of volume and targets the tail, so the 3-10 Nov A/B decides |
| (a) Hour-of-day windows (US open, US data) | **OFF** (`volguard.windows`) | History: 1.4-1.9x vol. Paper: moderately volatile minutes had the BEST mark-outs. Blacking them out would cost about 6% of volume for no measured gain |
| (b) Live 1-minute filter | **OFF** (`volguard.live.enabled`); thresholds at p99.9 per coin, calm 5 min | At p99 it made cost worse (40→44 and 175→207). At p99.9 it never fired. Its only use is the tail, so the A/B decides |
| (c) Pair advice ahead of events | **ON** (`volguard.pair`): from 120 min before an event to its end, leverage ×0.5, ADL trigger distance ×0.75 | Costs no volume and closes nothing. Lower leverage over a 2-3x vol window reduces liquidation risk for a held pair |
| Existing positions | Never closed by the guard | Reduce-only unwinds and the daily-loss halt work as before |

The points programs do not publish their weekly activity floors. The rule used here: keep a mode only if cost per $ volume improves AND at least 75% of volume remains (`tools/volguard_backtest.py --keep`).

**Next:** run `config.volguard-ab.example.yaml` (4 paper variants: off / events / live p99.9 / both) from 3 Nov to 10 Nov, which covers election night, NFP and CPI. Then re-run the backtest on its folder and flip the defaults if a mode pays.

## 4. Interface (shared core; the pair bot calls the same object)

```python
from lbot.volguard import VolGuard
vg = VolGuard.from_cfg(cfg, cfg["_root"], clock=clock, variant=variant)   # config section `volguard`
vg.observe(sym, reference_price, t)   # feed the reference price, at least one sample every few seconds
vg.reasons(sym, now)                  # [] = clear, else e.g. ["event:CPI"], ["window:us-open"], ["vol:range 61.2bps"], ["vol:calm"]
vg.blocked(sym, now)                  # bool: no new quotes, entries, flips or rebalances while True
vg.scheduled(now)                     # event or window blackout alone, all symbols
vg.pair_advice(now)                   # None, or PairAdvice(event, starts_in_s, leverage_scale, adl_scale)
vg.next_event(now)                    # the next Event(kind, name, at, start, end), UTC epoch seconds
vg.status(now)                        # dict for logs and the console
```

In the market maker, `Engine._eval_guards` feeds the Binance-based fair price and adds `vg.reasons()` to the market's guard reasons. Quotes are pulled and the risk gate refuses new non-reduce-only orders; reduce-only exits are untouched.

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
