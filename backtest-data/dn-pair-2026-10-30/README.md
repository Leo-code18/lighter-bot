# backtest-data/dn-pair-2026-10-30: the pair matrix at 72 h on 29e1ef1

Owner: the pair bot build (lbot/strategies/delta_neutral.py). Nothing here holds keys, accounts or signatures.
The same ten paper runs as `../dn-pair-2026-10-26` (run table there), started on 29e1ef1 at 01:41-01:45 SGT 27 Oct
and cut at 01:45:10 SGT 30 Oct. A 44-min laptop sleep (12:16-13:01 SGT 29 Oct) made four runs (rh-10x-taker,
lit-2x-vgoff, lit-3x-vgoff, lit-3x-vgon) stop on the safety watchdog and restart from flat; their journals hold both
runs, the tool sums them, and they were stopped after the cut.

| File / folder | What | Made by |
|---|---|---|
| `paper-*-72h/` | Journals (`dn-*.jsonl`), `summary.md` (the last run's state when copied), the run config | `python -m lbot.dn run --mode paper` via `dn-paper-*.lnk` |
| `matrix-72h.md` | The matrix table | `.venv\Scripts\python.exe tools\dn_matrix.py backtest-data\dn-pair-2026-10-30\paper-rh-5x-72h ... --until 2026-10-30T01:45:10+08:00` (all ten folders) |
| `basis-logs/` | The rh-10x and lit-5x-vgoff bot logs (72 h, no restart) cut at 01:42 SGT 30 Oct | the bots |
| `basis-72h-majors.md`, `basis-72h-lit.md` | Basis stats and timing backtest | `tools\dn_basis.py basis-logs\rh-10x-29e1ef1.log` (and the LIT log) |

Result in docs/delta-neutral-report.md section 4 ("72 h") and section 6.
