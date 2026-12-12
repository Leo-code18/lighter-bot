"""Supervisor for the delta-neutral pair bot: keeps `python -m lbot.dn run --mode <mode>` up.

    pythonw.exe run_dn.py --mode paper [--hours 24] [--config config.dn-active.yaml]
    pythonw.exe run_dn.py --mode testnet
    pythonw.exe run_dn.py --mode live        (passes --live; the bot STILL refuses without `live: true` and
                                              TxFlow's written bot permission in the config)

Same rules as run_bot.py, whose watchdog it reuses (restart 30 s after a crash, with its back-off when the bot keeps
exiting within 2 minutes of its start; stop on a STOP file, on a clean exit 0, or on a config/key problem exit 2),
with one change: a pair bot whose log has been quiet 2 minutes
(it logs every 30 s) is killed and restarted after 5 s, because TxFlow orders have no expiry and a hung bot
cannot hedge their fills. Every start cancels orphan orders on both venues before trading. Start it
ONLY through Explorer (the dn-*.lnk shortcuts from tools/make_dn_shortcuts.py): the Claude app kills the
processes its sessions started when it restarts. Notes go to logs/supervisor-<channel>.log.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import run_bot
from lbot import singleton
from run_bot import CREATE_NO_WINDOW, PY, RESTART_S, ROOT


def fresh_taken(state: Path | None, since: float) -> bool:
    """12 Dec audit 3, super-2: has a start of this supervisor opened its fresh paper run? True once the saved run
    (the bot's state file) was started at or after `since`, the supervisor's own start. A start that died before
    the bot's paper.resume check leaves the old run in place (or none), so the next start must still get --fresh."""
    if state is None:
        return True                                      # no saved paper run to tell from: first start only
    try:
        d = json.loads(state.read_text(encoding="utf-8"))
        return float((d.get("run") or {}).get("started") or 0.0) >= since
    except (OSError, ValueError, TypeError, AttributeError):
        return False                                     # missing or unreadable: a fresh run either way


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["paper", "testnet", "live"], required=True)
    ap.add_argument("--hours", type=float, default=None)
    ap.add_argument("--config", default=None, help="config file (default config.dn.yaml)")
    ap.add_argument("--fresh", action="store_true",
                    help="paper.resume: the first start opens a new paper run even if a saved one could continue")
    a = ap.parse_args()
    mode = a.mode
    (ROOT / "logs").mkdir(exist_ok=True)
    from lbot.dn_app import DN_BOT, DN_SUPERVISOR
    from lbot.strategies import dn_config as dncfg
    state = None                                         # the saved paper run (paper.resume), for --fresh
    try:
        cfg = dncfg.load_dn_config(a.config)
        channel = dncfg.channel(mode, cfg)
        if mode == "paper" and (cfg.get("paper") or {}).get("resume"):
            # the path DnApp.build saves a paper run to
            state = Path(cfg.get("_root") or ROOT) / "state" / f"{channel}-{cfg.get('env')}-paper.json"
    except Exception:                                    # the bot itself will report the config problem
        channel = f"dn-{mode}"
    run_bot.BOT_LOG = ROOT / "logs" / f"bot-{channel}.log"
    run_bot.QUIET_S = 120                                 # the pair bot logs a status line every 30 s
    if not singleton.acquire(DN_SUPERVISOR[mode] + channel[len(f"dn-{mode}"):]):
        run_bot.note(channel, "another supervisor is running; this one exits")
        return 0
    run_bot.note(channel, f"supervisor up (python {sys.executable})")
    cmd = [str(PY), "-m", "lbot.dn"] + (["--config", a.config] if a.config else []) + ["run", "--mode", mode]
    if mode == "live":
        cmd.append("--live")
    started = time.time()
    deadline = started + a.hours * 3600 if a.hours else None
    first, fresh, quick = True, bool(a.fresh), 0
    while True:
        if (ROOT / "STOP").exists():
            run_bot.note(channel, "STOP file present; not starting the bot")
            return 0
        if mode != "paper" and singleton.held_elsewhere(DN_BOT[mode]):
            run_bot.note(channel, f"a {mode} pair bot is already running outside this supervisor; waiting")
            time.sleep(RESTART_S)
            continue
        hrs = run_bot.hours_args(a.hours, deadline, first, time.time())
        if hrs is None:
            run_bot.note(channel, "the run's hours are up (they passed while the bot was down); supervisor exits")
            return 0
        # --fresh goes to the starts until one has opened the fresh run (12 Dec audit 3, super-2: a first start that
        # died before the bot's paper.resume check used it up); after that a restart must continue that run
        run, first = cmd + hrs + (["--fresh"] if fresh else []), False
        with open(ROOT / "logs" / f"console-{channel}-out.txt", "ab") as out, \
                open(ROOT / "logs" / f"console-{channel}-err.txt", "ab") as err:
            t0 = time.time()
            p = subprocess.Popen(run, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                 creationflags=CREATE_NO_WINDOW)
            run_bot.note(channel, f"bot started, pid {p.pid}: {' '.join(run[1:])}")
            code = run_bot.watch(channel, p)
        fresh = fresh and not fresh_taken(state, started)
        run_bot.note(channel, f"bot exited ({code})")
        if code == 0:
            run_bot.note(channel, "clean exit (requested stop or --hours reached); supervisor exits")
            return 0
        if code == 2:
            run_bot.note(channel, "bot reports a config/key problem (exit 2); supervisor exits")
            return 0
        # 13 Dec, O5: a bot that keeps exiting soon after its start (a venue that stays down) is retried less and less
        # often (run_bot.restart_wait); the wait still ends at once on a STOP file or at the run's end time
        quick = run_bot.quick_exits(quick, time.time() - t0)
        wait = 5 if code == "killed (quiet log)" else run_bot.restart_wait(quick)   # a hung bot left orders unwatched
        if code != "killed (quiet log)" and run_bot.backoff_note(quick, wait):
            run_bot.note(channel, run_bot.backoff_note(quick, wait))
        run_bot.pause(wait, deadline, lambda: (ROOT / "STOP").exists(), sleep=time.sleep, clock=time.time)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:                         # pythonw has no console: leave the reason behind
        import traceback
        run_bot.note("dn-crash", "supervisor crashed:\n" + traceback.format_exc())
        raise
