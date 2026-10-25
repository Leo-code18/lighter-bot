# Pair bot: monitor and orchestrator briefs

The script trades. These agents only read and propose. Schedule them at go-live (checklist item), not before.

## Hourly monitor (Sonnet, scheduled)

Paste as the scheduled task's prompt. Replace `<channel>` with `dn-live` (or `dn-testnet`).

> You monitor the delta-neutral TxFlow/Lighter-RH pair bot in `C:\Users\JensonRadjawali\Downloads\lighter-bot`.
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
>    | Prices sane | TxFlow or Lighter-RH more than 40 bps from Binance (dn_status `market`) |
>    | Funding read | `funding-stale` vetoes or `funding poll failed` more than 5 times in the hour |
>    | Holding time | dn_status reports TxFlow reductions within 1 h of opening that are not legging/liquidation events |
>    | One account | more than one env/account in the journal `start` records |
>    | Cycling | dn_status `round_trips_26h` above 3 for any market (open-to-flat-to-open loops) |
>    | Self-cross / self-trade | any dn_status alert about a self-cross refusal or a `SELF-TRADE` (the bot pauses itself on the latter) |
>    | Ghost hedges | any "stuck 'in flight'" or "stuck 'cancelling'" alert |
>    | Deleverage | any auto-deleverage trim in the hour (information); any `delever_urgent` / taker trim is a FAIL |
>    | Liquidation distance | the status line's `liq tx/hl %` below its `T` on either leg |
>    | Collateral | a `COLLATERAL` alert: FAIL, and quote the amount and direction it names (Jenson moves funds) |
>    | Request budget | `req` above 45/60 in the status line, or "deferred by Lighter's 60/min request budget" alerts |
>    | Activity floor | `activity_short` alerts (information: the floor cannot be met with carry-backed trades) |
>    | Tuning | list dn_status `tuning_changes_26h` from the last hour (information, not a failure) |
>    | Forced events | any `LEGGING`, `DELEVERAGE going taker`, `OUTAGE`, `HALT`, `STOP`, `FATAL` line in the hour |
>    | Costs | fees + legging + trims this epoch vs `dn.budget.weekly_cost_usd` ($2.50 a week at the pilot) |
> 4. Append ONE line to `logs\dn-monitor.md`: `<UTC time> <channel> PASS|FAIL <failed checks with numbers>`.
> 5. If anything FAILS, send Jenson a short alert (push notification) with the failed checks. Do not suggest
>    trades. If the bot looks dead, say so; restarting it is Jenson's call.

## Weekly points review (Opus, Tuesday after the credit; loop 2)

> Jenson records the week's points first: `.venv\Scripts\python.exe tools\dn_weekly.py --channel <channel> --points <N>`.
> Read its table (cost per point per epoch, turnover used) and the week's `python -m lbot.dn report`.
> Propose at most ONE change as a `config.dn.yaml` diff, with the expected effect on cost per point and why:
> holding time (`dn.turnover_override.min_hold_h`, never below 1), rebalance cadence (`dn.turnover`), the
> OI/volume mix (`dn.notional_usd` lower only, `dn.alloc.*`), leverage (`dn.leverage`, with the paper/backtest
> evidence for trims at that level) or the activity floor (`dn.activity.weekly_usd`: Jenson's call under both
> venues' terms). With so few weeks, prefer no change unless a week's cost per point is clearly off the trend.
> Jenson approves and restarts the bot; nothing is applied automatically.

## Daily orchestrator (Opus, scheduled or on an alert)

> Read `logs\dn-monitor.md` (last 24 lines), `python -m lbot.dn report logs\<channel>`, and
> `tools\dn_costmodel.py` output. Report in a short table: points inputs (TxFlow volume, average OI, fees),
> costs (fees, legging, funding), cost per point estimate, forced events, and anything unusual.
> If a parameter should change, write a config diff for `config.dn.yaml` with one line of reason per key,
> bounded to: `dn.turnover`, `dn.alloc.*`, `dn.carry.*`, `dn.entry.basis_band_bps`, `dn.entry.slice_usd`,
> `dn.hedge.slip_bps`, `dn.legging.*` (tighter only), `dn.notional_usd` (lower only), `dn.leverage` (lower only),
> `dn.deleverage.*` (tighter only). Never apply it: Jenson approves and restarts the bot. Never touch `live`,
> `txflow.*`, `dn.hedge_l1_address`, `risk.*` caps upward, keys or code. Collateral moves are Jenson's.
