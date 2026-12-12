"""Supervisor: keeps `python -m lbot run --mode <mode>` up. Adapted from predictions-cup-bot/run_live.py.

    pythonw.exe run_bot.py --mode paper [--hours 2.5]
    pythonw.exe run_bot.py --mode testnet
    pythonw.exe run_bot.py --mode live           (also passes --live to the bot; the bot STILL refuses
                                                  unless config.yaml has `live: true`)

Start it ONLY through Explorer (double-click the .lnk that tools/make_shortcuts.py creates, or
`explorer.exe lbot-<mode>.lnk`) so it is not a child of a Claude process: the Claude app kills the
processes its sessions started when it restarts. Plain Python on purpose: Defender audits scheduled
tasks and -ExecutionPolicy Bypass shells on this laptop.

It restarts the bot 30 s after a crash (after 3 crashes in a row within 2 minutes of their start: 60 s, 120 s,
then every 300 s, until a run lasts 10 minutes), kills and restarts a bot whose logs/bot.log has been quiet for
5 minutes (the bot logs a status line every 30 s), never starts a second bot (the bot's own named
mutex), and stops when a STOP file exists, when the bot exits cleanly (exit 0: requested stop, or
--hours reached), or when the bot reports a config/credential problem (exit 2).
Notes go to logs/supervisor-<mode>.log; bot output to logs/console-<mode>-out.txt / -err.txt.
"""
from __future__ import annotations

import argparse
import datetime as dt
import subprocess
import sys
import time
from pathlib import Path

from lbot import singleton

ROOT = Path(__file__).resolve().parent
PY = Path(sys.executable).with_name("python.exe")     # the console interpreter, not pythonw
QUIET_S = 300
RESTART_S = 30
TICK_S = 10
CREATE_NO_WINDOW = 0x08000000
# 13 Dec, O5: a bot that keeps exiting soon after its start (a venue that stays down: the start-up waits 40 s for the
# order books, then exits 1) was restarted every 30 s for the rest of the run, each start adding log lines and
# connections. After QUICK_IN_ROW exits in a row whose run lasted under QUICK_S, the waits grow by BACKOFF_S (the
# last one is the cap); a run of RESET_S or more starts the count again. A run in between neither counts nor resets.
QUICK_S = 120
QUICK_IN_ROW = 3
BACKOFF_S = (60, 120, 300)
RESET_S = 600
WAIT_STEP_S = 2              # a wait re-checks the STOP file and the run's end time this often


def note(mode: str, msg: str) -> None:
    with open(ROOT / "logs" / f"supervisor-{mode}.log", "a", encoding="utf-8") as f:
        f.write(f"{dt.datetime.now():%Y-%m-%dT%H:%M:%S} {msg}\n")


BOT_LOG = ROOT / "logs" / "bot.log"          # set in main() to logs/bot-<channel>.log


def log_age(now: float) -> float:
    try:
        return now - BOT_LOG.stat().st_mtime
    except OSError:
        return 0.0


def watch(mode: str, p: subprocess.Popen) -> int | str:
    started = last = time.time()
    grace_until = started + QUIET_S
    while True:
        code = p.poll()
        if code is not None:
            return code
        time.sleep(TICK_S)
        now = time.time()
        if now - last > 6 * TICK_S:          # the laptop slept: give the bot time to write again
            grace_until = now + 120
        last = now
        if now > grace_until and log_age(now) > QUIET_S:
            note(mode, f"bot.log quiet for {log_age(now):.0f} s; killing pid {p.pid} for a restart")
            p.kill()
            p.wait()
            return "killed (quiet log)"


def hours_args(hours: float | None, deadline: float | None, first: bool, now: float) -> list[str] | None:
    """`--hours` for this start of the bot: the full length on the first start, what is left of it on a restart.
    A restart used to get the full length again, so a run that crashed once outlived the end it was given.
    None: the hours are up (they passed while the bot was down), so there is nothing left to start."""
    if not hours:
        return []
    if first or deadline is None:
        return ["--hours", str(hours)]
    left = (deadline - now) / 3600.0
    # 12 Dec audit 3, super-4: under 0.00005 h left printed as "0.0000", which the bot read as no --hours (no end
    # time at all). The smallest value 4 decimals can carry instead: the bot starts and ends within a second
    return None if left <= 0 else ["--hours", f"{max(left, 0.0001):.4f}"]


def quick_exits(count: int, ran_s: float) -> int:
    """13 Dec, O5: the count of quick exits in a row after a run that lasted `ran_s` seconds."""
    if ran_s < QUICK_S:
        return count + 1
    return 0 if ran_s >= RESET_S else count


def restart_wait(count: int) -> float:
    """13 Dec, O5: seconds to wait before the next start, after `count` quick exits in a row: RESTART_S until there
    are QUICK_IN_ROW of them, then each step of BACKOFF_S, the last one for good."""
    if count < QUICK_IN_ROW:
        return float(RESTART_S)
    return float(BACKOFF_S[min(count - QUICK_IN_ROW, len(BACKOFF_S) - 1)])


def pause(secs: float, deadline: float | None, stop, sleep=None, clock=None) -> None:
    """13 Dec, O5: wait `secs` in steps of at most WAIT_STEP_S, and return early when `stop()` (the STOP file) is
    true or the run's end time has come; the caller's loop then acts on either, as after any wait. `sleep` and
    `clock` default to this module's time functions at call time; run_dn passes its own (its tests replace them)."""
    sleep, clock = sleep or time.sleep, clock or time.time
    end = clock() + secs
    while not stop():
        now = clock()
        left = min(end, deadline) - now if deadline is not None else end - now
        if left <= 0:
            return
        sleep(min(WAIT_STEP_S, left))


def backoff_note(count: int, wait: float) -> str | None:
    """13 Dec, O5: the supervisor log line for a back-off step, None while the wait is the plain RESTART_S."""
    if wait <= RESTART_S:
        return None
    return (f"{count} exits in a row within {QUICK_S} s of their start: waiting {wait:.0f} s before the next start "
            f"(back-off; a run of {RESET_S} s or more resets it to {RESTART_S} s)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["paper", "testnet", "live"], required=True)
    ap.add_argument("--hours", type=float, default=None)
    ap.add_argument("--config", default=None, help="config file (default config.yaml)")
    a = ap.parse_args()
    mode = a.mode
    (ROOT / "logs").mkdir(exist_ok=True)
    global BOT_LOG
    from lbot import config as cfgmod
    try:
        cfg = cfgmod.load_config(a.config)
        channel = cfgmod.channel_name(cfg, mode)
    except Exception:                                    # the bot itself will report the config problem
        channel = mode
    BOT_LOG = ROOT / "logs" / f"bot-{channel}.log"
    tag = f"-{Path(a.config).stem}" if a.config else ""
    if not singleton.acquire(singleton.SUPERVISOR[mode] + tag):
        note(mode, "another supervisor is running; this one exits")
        return 0
    note(mode, f"supervisor up (python {sys.executable})")
    cmd = [str(PY), "-m", "lbot"] + (["--config", a.config] if a.config else []) + ["run", "--mode", mode]
    if mode == "live":
        cmd.append("--live")
    deadline = time.time() + a.hours * 3600 if a.hours else None
    first, quick = True, 0
    while True:
        if (ROOT / "STOP").exists():
            note(mode, "STOP file present; not starting the bot")
            return 0
        if mode != "paper" and singleton.held_elsewhere(singleton.BOT[mode]):     # Global\\ name: any session
            note(mode, f"a {mode} bot is already running outside this supervisor; waiting")
            time.sleep(RESTART_S)
            continue
        hrs = hours_args(a.hours, deadline, first, time.time())
        if hrs is None:
            note(mode, "the run's hours are up (they passed while the bot was down); supervisor exits")
            return 0
        run, first = cmd + hrs, False
        with open(ROOT / "logs" / f"console-{channel}-out.txt", "ab") as out, \
                open(ROOT / "logs" / f"console-{channel}-err.txt", "ab") as err:
            t0 = time.time()
            p = subprocess.Popen(run, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                 creationflags=CREATE_NO_WINDOW)
            note(mode, f"bot started, pid {p.pid}: {' '.join(run[1:])}")
            code = watch(mode, p)
        note(mode, f"bot exited ({code})")
        if code == 0:
            note(mode, "clean exit (requested stop or --hours reached); supervisor exits")
            return 0
        if code == 2:
            note(mode, "bot reports a config/key problem (exit 2); supervisor exits")
            return 0
        quick = quick_exits(quick, time.time() - t0)                 # O5
        wait = restart_wait(quick)
        if backoff_note(quick, wait):
            note(mode, backoff_note(quick, wait))
        pause(wait, deadline, lambda: (ROOT / "STOP").exists())


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:                         # pythonw has no console: leave the reason behind
        import traceback
        note("crash", "supervisor crashed:\n" + traceback.format_exc())
        raise
