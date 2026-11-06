# lighter-bot (lbot)

A genuine two-sided market maker for perps (BTC, ETH, SOL) on **Lighter** and **TxFlow**: one core, plus one
adapter per venue. Post-only quotes priced off Binance, inventory skew and caps, no hedge, one account per venue.
Paper first, testnet next, live last.

| Doc | What |
|---|---|
| [docs/design.md](docs/design.md) | Strategy, limits, kill conditions, points-terms compliance |
| [docs/report.md](docs/report.md) | Paper results, risks, gaps, go-live checklist |
| [docs/readiness-2026-11-06.md](docs/readiness-2026-11-06.md) | Real-cash readiness audit, 6 Nov 2026: per-bot verdict, costs vs a stable-yield benchmark, blockers, eligibility text, next checks |
| [docs/testnet-setup.md](docs/testnet-setup.md) | Click-by-click Lighter testnet account, API key, `.env` |
| [docs/txflow-setup.md](docs/txflow-setup.md) | TxFlow: Terms flags, main and agent wallets, approving the agent, selftest, mainnet locks |
| [docs/audit-1.md](docs/audit-1.md), [docs/audit-2.md](docs/audit-2.md), [docs/audit-txflow.md](docs/audit-txflow.md) | Independent audits and their fixes |
| [docs/lighter-brief.md](docs/lighter-brief.md) | The research brief (venue, fees, API, eligibility) |
| [MOVING.md](MOVING.md), [paper-runs/](paper-runs/README.md) | Moving to another laptop; the paper-run logs and configs as a snapshot on GitHub |

## Modes

| Mode | Needs | Sends orders? |
|---|---|---|
| `paper` (default) | nothing | No. Reads public market data, simulates fills against the real tape |
| `testnet` | `.env` with test keys; `env: testnet`, `rh_testnet` or `txflow_testnet` | Yes, to a test exchange (fake money) |
| `live` | `.env` with live keys; `env: rh`, `mainnet` or `txflow`; **`live: true` in config.yaml AND `--live`**. TxFlow also needs `txflow.bot_permission_confirmed` and `permission_reference` (TxFlow's written permission) | Yes, real money |

## Run

```
.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider     # about 550 offline tests
.venv\Scripts\python.exe -m lbot check                         # config sanity, touches nothing
.venv\Scripts\python.exe -m lbot run --mode paper --hours 2    # in a terminal
.venv\Scripts\python.exe tools\make_shortcuts.py               # creates lbot-paper/testnet/live.lnk
explorer.exe lbot-paper.lnk                                    # windowless, supervised (use this for long runs)
.venv\Scripts\python.exe -m lbot report logs\paper             # summarise a paper run
.venv\Scripts\python.exe -m lbot selftest                      # testnet only: order lifecycle check (Lighter or TxFlow, by env)
```

Start long runs through Explorer (the `.lnk` files), never from a Claude session: the Claude app kills the
processes its sessions started when it restarts.

## Operate

| Want | Do |
|---|---|
| Status / positions / quotes / risk | `.venv\Scripts\python.exe -m lbot.ctl status` (`pos`, `quotes`, `risk`). With more than one bot running add `--to live` / `--to testnet` / `--to paper-rh` |
| Pause + cancel all | `... -m lbot.ctl kill`, then `... resume` |
| Exit every position (reduce-only) | `... -m lbot.ctl flatten` |
| Hard stop | create a file named `STOP` in this folder |
| Deposit / withdraw | `flatten`, wait until `pos` is flat, move the money, `rebase <USD>` (+ for a deposit, - for a withdrawal: today's start equity moves by exactly that amount), `resume`. Refused unless paused, flat, with no orders, and never while the daily-loss halt is on, so it cannot hide a trading loss |

Logs: `logs\bot-<channel>.log` (channel = `live`, `testnet`, `paper-rh`, `paper-testnet`, `paper-txflow`), journals in `logs\<mode>\`.

## Layout

`lbot/`: `engine.py` (tick loop), `quoting.py` (pure maths), `risk.py` (the order gate, halts, kill conditions),
`paper.py` (simulated venue), `lighter_exchange.py` + `signer_port.py` (Lighter; the only module touching the SDK
signer), `txflow_exchange.py` + `txflow_signer.py` + `txflow_marketdata.py` (TxFlow), `marketdata.py`, `reference.py`,
`config.py`, `console.py` + `ctl.py`, `app.py`, `selftest.py` and `txflow_selftest.py`.
Tools:
- `tools/txflow_setup.py`: approve the TxFlow agent from your own wallet;
- `tools/venue_compare.py`: the two-venue paper comparison;
- `tools/report_tables.py`.
`run_bot.py` is the supervisor. Copied from predictions-cup-bot: `singleton.py`, `ratelimit.py`, `journal.py`,
the console file channel, `ctl.py`, and the supervisor pattern.
