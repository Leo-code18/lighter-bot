# Paper runs (snapshot)

Snapshot of `logs/` and the run configs at 2026-11-10T10:36:28+00:00 UTC (commit 348ef5e), made by `tools/paper_runs.py snapshot`. Files are gzipped; `tools/paper_runs.py restore` puts them back in `logs/` and the bot folder. Paper positions start flat every run, so nothing else is needed to restart a run. The order-flow capture (`logs/orderflow-*`) is not here; its results are in `research/`.

| Run (logs/ folder) | Config | Files | Raw MB | Stored MB | Last write (SGT) |
|---|---|---|---|---|---|
| `(top-level bot and supervisor logs)` | - | 44 | 94.1 | 6.6 | 10 Nov 18:35 |
| `archive` | - | 193 | 28.9 | 1.8 | 27 Oct 13:23 |
| `carry` | - | 4 | 0.1 | 0.0 | 10 Nov 18:05 |
| `dn-paper` | - | 2 | 0.0 | 0.0 | 25 Oct 17:13 |
| `dn-paper-dn-smoke2` | - | 2 | 0.0 | 0.0 | 25 Oct 22:10 |
| `dn-paper-lit-2x-vgoff` | `config.dn-lit-2x-vgoff.yaml` | 5 | 1.0 | 0.1 | 30 Oct 02:37 |
| `dn-paper-lit-3x-vgoff` | `config.dn-lit-3x-vgoff.yaml` | 5 | 1.1 | 0.1 | 30 Oct 02:37 |
| `dn-paper-lit-3x-vgon` | `config.dn-lit-3x-vgon.yaml` | 5 | 1.1 | 0.1 | 30 Oct 02:37 |
| `dn-paper-lit-5x-vgoff` | `config.dn-lit-5x-vgoff.yaml` | 5 | 1.2 | 0.1 | 30 Oct 01:41 |
| `dn-paper-lit-5x-vgon` | `config.dn-lit-5x-vgon.yaml` | 5 | 1.2 | 0.1 | 30 Oct 01:41 |
| `dn-paper-rh-10x` | `config.dn-rh-10x.yaml` | 5 | 0.7 | 0.0 | 30 Oct 01:41 |
| `dn-paper-rh-10x-floor` | `config.dn-rh-10x-floor.yaml` | 5 | 0.8 | 0.1 | 30 Oct 01:41 |
| `dn-paper-rh-10x-taker` | `config.dn-rh-10x-taker.yaml` | 5 | 0.8 | 0.0 | 30 Oct 02:37 |
| `dn-paper-rh-20x` | `config.dn-rh-20x.yaml` | 5 | 0.8 | 0.0 | 30 Oct 01:41 |
| `dn-paper-rh-5x` | `config.dn-rh-5x.yaml` | 5 | 0.7 | 0.0 | 30 Oct 01:41 |
| `dn-paper-xmr` | `config.dn-xmr.yaml` | 15 | 2.9 | 0.2 | 10 Nov 18:35 |
| `dn-paper-xmr-2x` | `config.dn-xmr-2x.yaml` | 2 | 0.0 | 0.0 | 27 Oct 15:37 |
| `paper` | - | 13 | 12.7 | 1.1 | 25 Oct 19:16 |
| `paper-mainnet-litperp` | `config.litperp-paper.yaml` | 16 | 39.4 | 3.2 | 26 Oct 19:45 |
| `paper-mainnet-litspot` | `config.litspot-paper.yaml` | 16 | 41.7 | 4.6 | 26 Oct 19:45 |
| `paper-mainnet-litspot12d` | `config.litspot12d-paper.yaml` | 17 | 85.9 | 9.6 | 28 Oct 13:59 |
| `paper-mainnet-litspot12dlat` | `config.litspot12dlat-paper.yaml` | 62 | 522.5 | 49.2 | 07 Nov 23:16 |
| `paper-rh-lit` | `config.litrh-paper.yaml` | 16 | 37.9 | 2.8 | 26 Oct 19:45 |
| `paper-testnet` | `config.testnet-paper.yaml` | 4 | 1.0 | 0.0 | 25 Oct 18:28 |
| `paper-txflow` | `config.txflow-paper.yaml` | 7 | 7.5 | 0.4 | 25 Oct 19:23 |
| `trend-paper` | - | 5 | 0.2 | 0.0 | 29 Oct 23:32 |

Configs with no run folder: `config.dn-ab-fixed.yaml`, `config.dn-ab-tuned.yaml`, `config.dn-active.yaml`, `config.dn-carry-long.yaml`, `config.dn-carry-taker.yaml`, `config.dn-carry.yaml`, `config.dn-daily.yaml`, `config.dn-lit-2x-vgon.yaml`, `config.yaml`.
