"""Audit 12 Dec (fourth pass), area `super`: run_dn.py, run_bot.hours_args, the start/stop/deadline edges of a
paper run with paper.resume in lbot/dn_app.py and lbot/dn.py.

Every test drives run_dn.main() with a fake subprocess (nothing is started), a fake clock and tmp_path as the bot
folder. The fake "bot" applies the real paper_resume_check() to a real saved state file, or runs the real
lbot.dn.main() in-process with the network parts stubbed."""
import asyncio
import json
import sys
import types

import pytest

import run_bot
import run_dn
from lbot import awake, dn as dn_cli, singleton
from lbot.dn_app import DnApp, paper_resume_check
from lbot.strategies import dn_config as dncfg
from dn_fixtures import Clock, build_pair, make_cfg


def resume_cfg(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg["paper"] = {**cfg["paper"], "resume": True}
    cfg["_path"] = str(tmp_path / "config.dn-audit.yaml")
    dncfg.validate_dn(cfg)
    return cfg


class FakeTime:
    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakePopen:
    pid = 4242

    def __init__(self, args, **kw):
        self.args = list(args)


def harness(monkeypatch, tmp_path, cfg, argv, bot):
    """Run run_dn.main() with `bot(args, n) -> exit code` standing in for each start of the bot process."""
    (tmp_path / "logs").mkdir(exist_ok=True)
    ft = FakeTime(1_800_000_000.0)
    monkeypatch.setattr(run_dn, "ROOT", tmp_path)
    monkeypatch.setattr(run_bot, "ROOT", tmp_path)
    monkeypatch.setattr(run_dn, "time", ft)
    monkeypatch.setattr(dncfg, "load_dn_config", lambda *a, **k: cfg)
    monkeypatch.setattr(singleton, "acquire", lambda *a, **k: True)
    monkeypatch.setattr(run_dn.subprocess, "Popen", FakePopen)
    starts = []

    def watch(channel, p):
        starts.append(p.args)
        return bot(p.args, len(starts), ft)

    monkeypatch.setattr(run_bot, "watch", watch)
    monkeypatch.setattr(sys, "argv", ["run_dn.py"] + argv)
    assert run_dn.main() == 0
    return starts, ft


def saved_run(tmp_path, cfg, started, deadline):
    """A paper run saved by the bot (state file with accounts, run_info and run key)."""
    clock = Clock(started)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    ctl.run_info = {"started": started, "deadline": deadline, "hours": (deadline - started) / 3600.0}
    ctl.save_state()
    assert paper_resume_check(ctl.state_path, cfg, started + 60.0) is None
    return ctl.state_path


# ------------------------------------------------------------------------------------------------ super-1

def test_super_books_late_at_a_restart_ends_the_whole_run(tmp_path, monkeypatch, capsys):
    """A restart (tonight: five per bot) whose order books take more than 40 s to arrive (a Wi-Fi blip, a venue's
    socket slow to answer) raises EnvError in DnApp.run, which lbot.dn.main turns into exit 2, the code the
    supervisor reads as "config/key problem" and stops for good. A transient connectivity failure ends a week-long
    run with nobody watching it; a failure one step earlier (the REST spec load in build) is exit 1 and is retried."""
    cfg = resume_cfg(tmp_path)

    class SilentFeed:
        async def run(self):
            await asyncio.sleep(3600)

        async def wait_ready(self, timeout):
            return False                                   # the books did not come within the wait

        def stop(self):
            pass

    async def build(self):
        self.tx_feed, self.hl_feed = SilentFeed(), SilentFeed()

    import lbot.app
    monkeypatch.setattr(lbot.app, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(DnApp, "build", build)
    monkeypatch.setattr(awake, "hold", lambda: None)

    codes = []

    def bot(args, n, ft):
        if n == 1:                                         # the real CLI, in-process, with the books late
            codes.append(dn_cli.main(["--config", cfg["_path"], "run", "--mode", "paper", "--hours", "100"]))
            return codes[-1]
        return 0                                           # a second start: the network is back

    starts, _ = harness(monkeypatch, tmp_path, cfg, ["--mode", "paper", "--hours", "168",
                                                      "--config", cfg["_path"]], bot)
    err = capsys.readouterr().err
    assert "order books did not arrive" in err             # the failure is the one meant, nothing else
    sup = (tmp_path / "logs" / f"supervisor-{dncfg.channel('paper', cfg)}.log").read_text(encoding="utf-8")
    assert len(starts) == 2, (f"a 40 s data outage at a restart stopped the supervisor for good: bot exit "
                              f"{codes}, supervisor: {sup.splitlines()[-1]!r}")


# ------------------------------------------------------------------------------------------------ super-2

def test_super_fresh_is_spent_on_a_start_that_died_before_it_could_use_it(tmp_path, monkeypatch):
    """`run_dn.py --fresh` passes --fresh to the FIRST start only. When that start dies before build() reaches the
    paper.resume check (a network error while loading the market specs: exit 1), the restart 30 s later goes without
    --fresh and CONTINUES the saved run the owner asked to replace (its accounts, positions, ledger and end time)."""
    cfg = resume_cfg(tmp_path)
    t0 = 1_800_000_000.0
    state = saved_run(tmp_path, cfg, t0 - 48 * 3600.0, t0 + 120 * 3600.0)   # an old run with 5 days left
    seen = {}

    def bot(args, n, ft):
        if n == 1:
            return 1                                       # aiohttp error in _lighter_specs: before the check
        seen["why"] = paper_resume_check(state, cfg, ft.time(), "--fresh" in args)
        return 0

    starts, _ = harness(monkeypatch, tmp_path, cfg, ["--mode", "paper", "--hours", "168", "--fresh",
                                                      "--config", cfg["_path"]], bot)
    assert "--fresh" in starts[0]
    assert seen["why"] is not None, "the run the owner started with --fresh continued the old saved run"


# ------------------------------------------------------------------------------------------------ super-3

@pytest.mark.xfail(strict=False, reason="open: super-3, not fixed in this round")
def test_super_a_restart_after_the_saved_end_opens_a_new_run(tmp_path, monkeypatch):
    """The supervisor's deadline is its own start + --hours; a resumed run keeps its saved deadline. After a Windows
    restart the owner relaunches the shortcut (fixed --hours 168) and the bot resumes the saved run, which ends
    sooner. If the bot crashes shortly before its saved end and the 30 s restart lands after it, the supervisor
    still has hours left, starts the bot, and paper_resume_check sets the finished run aside (.prev) and opens a
    FRESH run with new accounts that runs for days: the run did not end once, as it was meant to."""
    cfg = resume_cfg(tmp_path)
    t0 = 1_800_000_000.0
    end = t0 + 100 * 3600.0
    state = saved_run(tmp_path, cfg, t0 - 68 * 3600.0, end)   # 68 h done before the Windows restart
    seen = []

    def bot(args, n, ft):
        why = paper_resume_check(state, cfg, ft.time(), "--fresh" in args)
        seen.append(why)
        if n == 1:
            ft.t = end - 10.0                              # resumed; crashes 10 s before its own end
            return 1
        return 0

    starts, ft = harness(monkeypatch, tmp_path, cfg, ["--mode", "paper", "--hours", "168",
                                                       "--config", cfg["_path"]], bot)
    assert seen[0] is None                                 # the first start resumed the saved run
    assert len(starts) == 1 or seen[1] is None, \
        f"a restart after the run's end opened a new paper run: {seen[1]!r}, --hours {starts[1][-1]}"


# ------------------------------------------------------------------------------------------------ super-4

def test_super_the_last_fraction_of_a_second_restarts_a_run_with_no_end(tmp_path):
    """hours_args formats what is left with 4 decimals. A restart with under 0.18 s left (0.00005 h) gets
    `--hours 0.0000`, which the bot reads as 0.0 = no --hours at all: `deadline = ... if hours else None`. A fresh
    paper run (or a run without paper.resume, or the market maker, which shares hours_args) then has NO end time
    and runs until someone stops it, after its supervisor's hours were up."""
    t0 = 1_800_000_000.0
    sup_deadline = t0 + 168 * 3600.0
    args = run_bot.hours_args(168.0, sup_deadline, False, sup_deadline - 0.1)
    assert args is not None                                # 0.1 s left: the supervisor still starts the bot
    hours = float(args[1])                                 # what argparse hands the bot
    cfg = resume_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, Clock(sup_deadline - 0.1), cfg)
    app = DnApp.__new__(DnApp)
    app.ctl, app.hours, app.fresh_why = ctl, hours, "no saved run"
    rec = app._paper_run(sup_deadline - 0.1)
    assert rec["run_deadline"] is not None, f"--hours {args[1]}: the restarted run has no end time"
