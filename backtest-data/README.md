# backtest-data: paper runs behind docs/report.md

These are copies of the bot's paper journals: `logs/` is gitignored, so the meaningful runs live here.

All runs are **paper**. They read PUBLIC market data only, send nothing, and simulate fills only from real trades through our price (docs/design.md §11).

Secret check, done 25 Oct 2026:
- the files hold market events and simulated orders only;
- no keys, account indexes, addresses or signatures;
- `run-config.yaml` is the config file each run used; there are no credentials in it.

## Runs

Times are SGT (UTC+8). "Active h" counts only time the bot was running; a laptop sleep is not counted.

| Folder | Venue (data source) | Variants | Dates | Active h | Fills | Used in |
|---|---|---|---|---|---|---|
| `lighter-rh-2026-10-25/` | Lighter on Robinhood, mainnet public data (`env: rh`) | 11: w2_all_g1, w3, w3_all, w3_all_g1, w3_fast_g1, w3_flow_g1, w3_pf_g1, w3_req, w5, w5_all_g1, w8_all_g1 | 25 Oct 16:16-19:16 | 3.00 each, no gaps | 3 to 364 per variant | report §2, design §10, report §3 |
| `txflow-2026-10-25/` | TxFlow mainnet public data (`env: txflow`); VIP0 fees charged (maker 1.5 bps, taker 4.5 bps) | 5: tx_w3, tx_w5, tx_w3_all_g1, tx_w5_all_g1, tx_w8_all_g1 | 25 Oct 16:53-19:23 | 2.50 each, no gaps | 0 to 36 | report §3 |
| `lighter-testnet-2026-10-25/` | Lighter testnet public data (`env: testnet`) | 2: tn_w3, tn_w3_all | 25 Oct 16:16-18:28 | 2.20 each | 0: never quoted. Testnet books were stale and wide, and its prices did not match Binance, so the guards held | report §2 ("Other runs") |
| `archive/lighter-rh-2026-10-23-CUT-by-sleep/` | Lighter-RH mainnet public data | 10 (no w3_req) | 23 Oct 22:57 to 24 Oct 03:10 | **0.07**: CUT, the laptop slept about 4.2 h | 0 to 18 | Not used; kept for the record |
| `archive/lighter-testnet-2026-10-23-CUT-by-sleep/` | Lighter testnet public data | 2 | 23 Oct 22:54 to 24 Oct 03:10 | **0.12**: CUT, the laptop slept | 81 to 89 (synthetic testnet flow) | Not used |

**Variant names.**
- `wN` = half-spread N bps.
- `all` = fast pull + tape-flow guard + post-fill widening.
- `g1` = routine batches every 1 s.
- `req` = a batch counts as one request on Lighter's 60/min budget.
- `tx_` / `tn_` = the TxFlow / testnet copy of the same setting.

Each run had $500 capital, $80 quotes, caps of $200 per market and $400 gross, and BTC, ETH and SOL.

## Files

| File | What |
|---|---|
| `<variant>-<yyyymmdd>.jsonl` | The journal, one JSON event per line. `kind` is one of: `start` (variant, fees, latencies), `status` (every 30 s: P&L, inventory, sends), `fill`, `markout`, `op`, `guard`, `veto`, `stop` |
| `summary.md` / `summary.json` | The bot's own end-of-run summary |
| `run-config.yaml` | The config file of the run (defaults: `lbot/config.py` at the matching commit) |

## How docs/report.md was made

Run from the repo root with the venv:

```bash
.venv\Scripts\python.exe tools\report_tables.py backtest-data\lighter-rh-2026-10-25
```

That gives report §2 (per-variant table and inventory ranges) and design §10.

```bash
.venv\Scripts\python.exe tools\venue_compare.py backtest-data\lighter-rh-2026-10-25 backtest-data\txflow-2026-10-25 --pairs w3=tx_w3,w5=tx_w5,w3_all_g1=tx_w3_all_g1,w5_all_g1=tx_w5_all_g1,w8_all_g1=tx_w8_all_g1
```

That gives report §3, over the overlap window 16:53-19:16 SGT.

```bash
.venv\Scripts\python.exe -m lbot report backtest-data\txflow-2026-10-25
```

That prints one run's own summary.

Code at the time of the runs:
- the Lighter-RH and testnet runs ran commit 82ee24c;
- the TxFlow run ran the TxFlow paper venue later committed in 62dfebe.

The report tools read the journals only, so any later commit reproduces the tables.

## LIT runs (26 Oct 2026, `lit-2026-10-26/`)

All three are paper runs on public data, 26 Oct 13:44-19:44 SGT: 6.00 active hours each, no gaps, 14 variants each. Results and verdict: docs/lit.md.

| Folder | Venue (data source) | Account / fees in paper | Fills per variant | Extra |
|---|---|---|---|---|
| `lighter-litperp/` | Lighter mainnet LIT perp (market 120, `env: mainnet`) | Standard, 0/0 bps | 4 to 835 | - |
| `lighter-litspot/` | Lighter mainnet LIT/USDC spot (market 2049) | Premium, 0.4/2.8 bps, 100 ms latency | 1 to 1,004 | `lpp_snap` events: real top-25 book levels plus each variant's resting orders, about once a minute (357 snapshots) |
| `rh-litperp/` | Lighter-RH LIT perp (market 5, `env: rh`) | Standard | 3 to 301 | - |

Variants are the earlier set plus 12 and 20 bps, and `_vg` copies with the volatility guard on (events + LIT p99.9 live filter). Rebuild docs/lit.md §1-3:

```bash
.venv\Scripts\python.exe tools\lit_report.py
```

The delta-neutral pair's LIT data is in `dn-pair-2026-10-26/`, maintained by that session.
