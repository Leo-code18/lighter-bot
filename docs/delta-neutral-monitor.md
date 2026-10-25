# Pair bot: monitor and orchestrator briefs

The script trades. These agents only read and propose. Schedule them at go-live (checklist item), not before.

## Hourly monitor (Sonnet, scheduled)

Paste as the scheduled task's prompt. Replace `<channel>` with `dn-live` (or `dn-testnet`).

> You monitor the delta-neutral TxFlow/Hyperliquid pair bot in `C:\Users\JensonRadjawali\Downloads\lighter-bot`.
> You may ONLY read. Never run `lbot.ctl`, never create or delete `STOP`, never edit any file except
> `logs/dn-monitor.md`, never place, cancel or size an order, never touch `.env` or config.
>
> 1. Run `.venv\Scripts\python.exe tools\dn_status.py --channel <channel>` and read its line, status and alerts.
> 2. Read the last 200 lines of `logs\bot-<channel>.log` and `logs\<channel>\summary.md`.
> 3. Check, and say PASS / FAIL with the number behind it:
>    | Check | FAIL when |
>    |---|---|
>    | Bot alive | log older than 120 s |
>    | Hedged | any market's `naked` above $15 in the last status line |
>    | Prices sane | TxFlow or Hyperliquid more than 40 bps from Binance (dn_status `market`) |
>    | Funding read | `funding-stale` vetoes or `funding poll failed` more than 5 times in the hour |
>    | Holding time | dn_status reports TxFlow reductions within 1 h of opening that are not legging/liquidation events |
>    | One account | more than one env/account in the journal `start` records |
>    | Forced events | any `LEGGING`, `LIQUIDATION DISTANCE`, `OUTAGE`, `HALT`, `STOP` line in the hour |
>    | Costs | fees + legging this epoch vs the plan in docs/delta-neutral.md (daily: about $4.50 a day per $3k leg) |
> 4. Append ONE line to `logs\dn-monitor.md`: `<UTC time> <channel> PASS|FAIL <failed checks with numbers>`.
> 5. If anything FAILS, send Jenson a short alert (push notification) with the failed checks. Do not suggest
>    trades. If the bot looks dead, say so; restarting it is Jenson's call.

## Daily orchestrator (Opus, scheduled or on an alert)

> Read `logs\dn-monitor.md` (last 24 lines), `python -m lbot.dn report logs\<channel>`, and
> `tools\dn_costmodel.py` output. Report in a short table: points inputs (TxFlow volume, average OI, fees),
> costs (fees, legging, funding), cost per point estimate, forced events, and anything unusual.
> If a parameter should change, write a config diff for `config.dn.yaml` with one line of reason per key,
> bounded to: `dn.turnover`, `dn.alloc.*`, `dn.carry.*`, `dn.entry.basis_band_bps`, `dn.entry.slice_usd`,
> `dn.hedge.slip_bps`, `dn.legging.*` (tighter only), `dn.notional_usd` (lower only). Never apply it: Jenson
> approves and restarts the bot. Never touch `live`, `txflow.*`, `risk.*` caps upward, keys or code.
