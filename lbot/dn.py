"""CLI for the delta-neutral pair bot (TxFlow leg + Hyperliquid hedge). Config: config.dn.yaml.

    python -m lbot.dn check                        validate config + gate, touch nothing
    python -m lbot.dn run --mode paper --hours 6   public data from both venues, simulated fills
                                                   (config paper.resume: a restart continues the saved paper
                                                   accounts until the run's end time; --fresh starts over)
    python -m lbot.dn run --mode testnet           test exchanges, test keys from .env
    python -m lbot.dn run --mode live --live       real money: refused unless config `live: true` AND
                                                   txflow.bot_permission_confirmed + permission_reference
    python -m lbot.dn report [logs/dn-paper]       tables from the journals (no folder: --config's own)
    python -m lbot.dn selftest                     testnet only: Hyperliquid hedge open/close through the gate

Long runs: start them through Explorer (dn-paper.lnk etc. from tools/make_dn_shortcuts.py), never from a
Claude session: the Claude app kills the processes its sessions started when it restarts.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from . import config as core
from .envs import EnvError
from .strategies import dn_config as dncfg


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="lbot.dn", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=None, help=f"default {dncfg.DN_CONFIG}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--mode", choices=core.MODES, default=None)
    r.add_argument("--live", action="store_true", help="key 2 of 2 for real-money trading")
    r.add_argument("--hours", type=float, default=None)
    r.add_argument("--fresh", action="store_true",
                   help="paper.resume: start a new paper run even if a saved one could continue")
    rep = sub.add_parser("report")
    rep.add_argument("folder", nargs="?", default=None,
                     help="journal folder (default: the one --config's run journals to, logs/<channel>)")
    # 12 Dec audit 2, journal-1: the report covers the folder's last run; --all is the old whole-folder view
    rep.add_argument("--all", action="store_true", help="add up every run in the folder, not only the last one")
    # 12 Dec audit 2, review E: an earlier run stays readable after a newer one started in the same folder
    rep.add_argument("--run", type=int, default=-1, metavar="N",
                     help="show run N of the folder (0 = oldest, negative counts from the end; default -1, the last)")
    sub.add_parser("check")
    sub.add_parser("selftest")
    a = ap.parse_args(argv)

    if a.cmd == "report":
        from .strategies.dn_report import report_cli
        folder = a.folder
        if folder is None:
            # 13 Dec audit 5, end-1: the journal of --config's channel. It read logs/dn-paper whatever --config said,
            # so the documented `--config config.dn-lighter-hedge.yaml report` found nothing. An explicit folder wins
            # and needs no config; a config that cannot be read falls back to the old default and says so
            try:
                c = dncfg.load_dn_config(a.config)
                folder = str(Path(c["_root"]) / "logs" / dncfg.channel(c["mode"], c))
            except Exception as e:  # noqa: BLE001 - the old default, said
                folder = "logs/dn-paper"
                print(f"config problem ({e}): reporting {folder} instead", file=sys.stderr)
        return report_cli(folder, all_runs=a.all, run=a.run)
    try:
        cfg = dncfg.load_dn_config(a.config)
    except (core.ConfigError, EnvError) as e:
        print(f"config problem: {e}", file=sys.stderr)
        return 2
    if a.cmd == "selftest":
        from .app import setup_logging
        from .strategies.dn_selftest import run_selftest
        setup_logging(Path(cfg["_root"]), "dn-testnet-selftest")
        return asyncio.run(run_selftest(cfg))
    if a.cmd == "check":
        mode = cfg["mode"]
        for m in dict.fromkeys((mode, "live")):          # the configured mode, and what live would say
            try:
                dncfg.check_pair_gate(cfg, m, m == "live")
                print(f"mode {m}: gate OPEN")
            except EnvError as e:
                print(f"mode {m}: gate says: {e}")
        d = cfg["dn"]
        if dncfg.boost_on(cfg):
            side = {1: "LONG primary / short hedge", -1: "SHORT primary / long hedge", 0: "not held"}
            print("fixed directions (dn.boost): " + ", ".join(f"{s} {side[v]}" for s, v in d["boost"]["directions"].items())
                  + f"; entered at a carry of {d['boost']['min_carry_pct_h']:+.5f} %/h or better")
            auto = dncfg.boost_auto(cfg)
            if auto:
                print(f"hourly rule (dn.boost.auto): those are where each market STARTS. Each then follows the settled "
                      f"funding gap of the last {auto[0]} h and turns when the other direction leads by more than "
                      f"{auto[1]} h")
        if d["funding"].get("settled"):
            print("funding is booked at what the two exchanges settled (dn.funding.settled), read after each hour")
        print(f"mode={mode} env={d.get('primary_env') or cfg['env']} hedge_env={d['hedge_env']} ({dncfg.hedge_venue(cfg)}) "
              f"live_key1={cfg['live']} permission={cfg['txflow']['bot_permission_confirmed']} "
              f"markets={cfg['markets']} collateral txflow={cfg['capital_usd']} hedge={d['hedge_capital_usd']} "
              f"leverage={d['leverage']} notional/leg={dncfg.pair_notional(cfg):.0f} turnover={d['turnover']} "
              f"{dncfg.turnover(cfg)} budget=${d['budget']['weekly_cost_usd']}/week "
              f"activity_floor=${d['activity']['weekly_usd']}/week tuning={'on' if d['tuning']['enabled'] else 'off'}")
        return 0

    mode = a.mode or cfg["mode"]
    from .app import setup_logging
    from .dn_app import DnApp
    setup_logging(Path(cfg["_root"]), dncfg.channel(mode, cfg))
    app = DnApp(cfg, mode, bool(a.live))
    try:
        asyncio.run(app.run(a.hours, fresh=bool(a.fresh)))
    except (EnvError, core.ConfigError) as e:
        print(f"refusing to start: {core.scrub(str(e))}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    return app.exit_code


if __name__ == "__main__":
    sys.exit(main())
