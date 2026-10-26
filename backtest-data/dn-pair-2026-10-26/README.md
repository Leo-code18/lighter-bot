# backtest-data/dn-pair-2026-10-26: the delta-neutral pair (TxFlow + Lighter-RH)

Owner: the pair bot build (lbot/strategies/delta_neutral.py). Nothing here holds keys, accounts or signatures.

| File / folder | What | Made by |
|---|---|---|
| `levbt-btc-eth-sol.md` | 183-day auto-deleverage backtest, BTC/ETH/SOL at 5/10/20x, $250 + $250 | `tools\dn_lev_backtest.py` (Binance 1m klines 25 Apr - 25 Oct 2026) |
| `levbt-lit.md` | The same for LIT at 2/3/5x (Lighter-RH LIT: 5x max, 12% maintenance) | `tools\dn_lev_backtest.py --markets LIT --levs 2,3,5` |
| `paper-*/` (added at 24 h and 72 h) | Paper journals of the live-data matrix runs (`dn-*.jsonl`, `summary.md`, the run config) | `python -m lbot.dn run --mode paper` via `dn-paper-*.lnk` |

Paper runs (all $250 on TxFlow + $250 on Lighter-RH, public data only, simulated fills):

| Run | Markets | Leverage | Other | Start (SGT) | Code |
|---|---|---|---|---|---|
| rh-5x, rh-10x, rh-20x | BTC, ETH, SOL | 5 / 10 / 20 | defaults (carry first, maker-first hedges) | 26 Oct 00:54 | 2ff3dc4 |
| rh-10x-floor | BTC, ETH, SOL | 10 | $20k/week activity floor, no budget | 26 Oct 00:54 | 2ff3dc4 |
| rh-10x-taker | BTC, ETH, SOL | 10 | IOC hedges at once (A/B vs maker-first) | 26 Oct 13:30 | 32faf3f |
| lit-2x-vgoff | LIT | 2 | volatility guard off | 26 Oct 13:44 | 32faf3f |
| lit-3x-vgon / -vgoff | LIT | 3 | guard on (events, live filter at LIT p99.9 205.5/142.4 bps, pair advice) / off | 26 Oct 13:44 | 32faf3f |
| lit-5x-vgon / -vgoff | LIT | 5 | the same | 26 Oct 13:44 / 13:47 | 32faf3f |

TxFlow allows about 10 market-data websockets per IP: an 11th run was refused (HTTP 429), so `lit-2x-vgon` was
dropped (at 2x LIT barely trims: 0.11 trims a day in 183 days, so the guard comparison is run at 3x and 5x).

Tables: `.venv\Scripts\python.exe tools\dn_matrix.py backtest-data\dn-pair-2026-10-26\paper-rh-10x ...`
(the same tool reads `logs\dn-paper-*` while the runs are live).
