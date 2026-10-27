# backtest-data/dn-pair-2026-10-27: clean 24 h of the pair matrix on 29e1ef1

Owner: the pair bot build (lbot/strategies/delta_neutral.py). Nothing here holds keys, accounts or signatures.
The same ten paper runs as `../dn-pair-2026-10-26` (run table there), restarted on 29e1ef1 at 01:41-01:45 SGT
27 Oct after the two paper bugs of the first 24 h; snapshot at 02:31 SGT 28 Oct (24.8 h).

| File / folder | What | Made by |
|---|---|---|
| `paper-*-24h/` | Journals (`dn-*.jsonl`), `summary.md`, the run config (`run-config.yaml`) | `python -m lbot.dn run --mode paper` via `dn-paper-*.lnk` |
| `matrix-24h.md` | The matrix table | `.venv\Scripts\python.exe tools\dn_matrix.py backtest-data\dn-pair-2026-10-27\paper-rh-5x-24h ...` (all ten folders) |
| `basis-logs/` | The rh-10x and lit-2x-vgoff bot logs cut at 02:31 SGT (30 s status lines) | the bots |
| `basis-24h-majors.md`, `basis-24h-lit.md` | Basis stats and timing backtest | `tools\dn_basis.py basis-logs\rh-10x-29e1ef1.log` (and the LIT log) |

Result in docs/delta-neutral-report.md section 4 ("Clean 24 h") and section 6: no market's carry cleared the entry
bar (0.00074 %/h) in the window, so only the activity-floor run traded.
