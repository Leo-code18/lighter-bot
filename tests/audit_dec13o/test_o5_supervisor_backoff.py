"""13 Dec, O5: the supervisors back off when the bot keeps exiting soon after its start (a venue that stays down: the
start-up waits 40 s for the order books, then exits 1). After 3 exits in a row whose run lasted under 120 s the waits
are 60 s, 120 s, then 300 s for good; a run of 600 s or more resets it to 30 s. A STOP file still ends a long wait
within a few seconds, the run's own end time still ends the supervisor, and run_dn's 5 s restart after a quiet-log
kill keeps its 5 s.

run_dn.main() and run_bot.main() are driven with a fake clock, a fake subprocess and tmp_path as the bot folder:
nothing is started."""
import sys

import pytest

import run_bot
import run_dn
from lbot import config as cfgmod, singleton
from lbot.strategies import dn_config as dncfg
from dn_fixtures import make_cfg


# ------------------------------------------------------------------ the pure parts


def waits_after(runs):
    """The wait after each exit, for runs of these lengths (seconds)."""
    out, n = [], 0
    for r in runs:
        n = run_bot.quick_exits(n, r)
        out.append(run_bot.restart_wait(n))
    return out


def test_three_quick_exits_then_60_120_300_capped():
    assert waits_after([45] * 8) == [30, 30, 60, 120, 300, 300, 300, 300]


def test_a_long_run_resets_to_30():
    assert waits_after([45, 45, 45, 45, 600, 45, 45, 45]) == [30, 30, 60, 120, 30, 30, 30, 60]
    assert waits_after([45, 45, 45, 3600.0]) == [30, 30, 60, 30]


def test_a_run_between_120_and_600_s_neither_counts_nor_resets():
    assert waits_after([45, 45, 300, 45]) == [30, 30, 30, 60]
    assert waits_after([45, 45, 45, 45, 300, 45]) == [30, 30, 60, 120, 120, 300]
    assert waits_after([119.9, 119.9, 119.9]) == [30, 30, 60]
    assert waits_after([120.0, 120.0, 120.0]) == [30, 30, 30]


def test_backoff_note_only_for_a_back_off_step():
    assert run_bot.backoff_note(2, 30.0) is None
    assert "waiting 60 s" in run_bot.backoff_note(3, 60.0)


class Clock:
    def __init__(self, t=1_800_000_000.0, stop_at=None):
        self.t, self.stop_at, self.naps = t, stop_at, []

    def time(self):
        return self.t

    def sleep(self, s):
        self.naps.append(s)
        self.t += s

    def stop(self):
        return self.stop_at is not None and self.t >= self.stop_at


def test_pause_sleeps_in_short_steps_for_the_whole_wait():
    c = Clock()
    t0 = c.t
    run_bot.pause(300.0, None, c.stop, sleep=c.sleep, clock=c.time)
    assert c.t == pytest.approx(t0 + 300.0) and max(c.naps) <= run_bot.WAIT_STEP_S


def test_pause_ends_within_a_step_of_a_stop_file():
    c = Clock()
    c.stop_at = c.t + 37.0
    run_bot.pause(300.0, None, c.stop, sleep=c.sleep, clock=c.time)
    assert c.stop_at <= c.t <= c.stop_at + run_bot.WAIT_STEP_S


def test_pause_ends_at_the_run_end_time():
    c = Clock()
    end = c.t + 41.5
    run_bot.pause(300.0, end, c.stop, sleep=c.sleep, clock=c.time)
    assert c.t == pytest.approx(end)


def test_pause_after_the_end_time_returns_at_once():
    c = Clock()
    run_bot.pause(30.0, c.t - 1.0, c.stop, sleep=c.sleep, clock=c.time)
    assert not c.naps


# ------------------------------------------------------------------ run_dn.main()


class FakePopen:
    pid = 4242

    def __init__(self, args, **kw):
        self.args = list(args)


class FakeTime(Clock):
    """run_dn's time module: the STOP file appears in tmp_path at stop_at."""

    def __init__(self, root, stop_at=None):
        super().__init__(stop_at=stop_at)
        self.root = root

    def sleep(self, s):
        super().sleep(s)
        if self.stop_at is not None and self.t >= self.stop_at:
            (self.root / "STOP").write_text("")


def dn_harness(monkeypatch, tmp_path, hours, bot, stop_at=None):
    """run_dn.main() with `bot(n, ft) -> exit code` for each start (it advances ft.t by the run's length).
    Returns (start times, end time, supervisor log)."""
    (tmp_path / "logs").mkdir(exist_ok=True)
    cfg = make_cfg(tmp_path)
    ft = FakeTime(tmp_path, stop_at)
    monkeypatch.setattr(run_dn, "ROOT", tmp_path)
    monkeypatch.setattr(run_bot, "ROOT", tmp_path)
    monkeypatch.setattr(run_dn, "time", ft)
    monkeypatch.setattr(dncfg, "load_dn_config", lambda *a, **k: cfg)
    monkeypatch.setattr(singleton, "acquire", lambda *a, **k: True)
    monkeypatch.setattr(run_dn.subprocess, "Popen", FakePopen)
    starts = []

    def watch(channel, p):
        starts.append(ft.t)
        return bot(len(starts), ft)

    monkeypatch.setattr(run_bot, "watch", watch)
    monkeypatch.setattr(sys, "argv", ["run_dn.py", "--mode", "paper"] + (["--hours", str(hours)] if hours else []))
    assert run_dn.main() == 0
    log = (tmp_path / "logs" / f"supervisor-{dncfg.channel('paper', cfg)}.log").read_text(encoding="utf-8")
    return starts, ft.t, log


def down(n, ft):
    """A start whose order books never come: 45 s, then exit 1."""
    ft.t += 45.0
    return 1


def gaps(starts):
    return [round(b - a, 6) for a, b in zip(starts, starts[1:])]


def test_dn_venue_down_backs_off(tmp_path, monkeypatch):
    starts, end, log = dn_harness(monkeypatch, tmp_path, 1.0, down)
    # 45 s runs: the waits 30, 30, 60, 120, 300, 300 ... until the hour is up
    assert gaps(starts)[:6] == [75.0, 75.0, 105.0, 165.0, 345.0, 345.0]
    assert len(starts) == 14                                     # every 30 s it was 48 starts in the hour
    assert end == pytest.approx(starts[0] + 3600.0)              # the end time still ends it, mid-wait
    assert "3 exits in a row within 120 s of their start: waiting 60 s before the next start" in log
    assert "waiting 300 s before the next start" in log
    assert "the run's hours are up" in log


def test_dn_stop_file_ends_a_long_wait_within_seconds(tmp_path, monkeypatch):
    t0 = 1_800_000_000.0
    stop_at = t0 + 75 + 75 + 105 + 165 + 45 + 100.0              # 100 s into the first 300 s wait
    starts, end, log = dn_harness(monkeypatch, tmp_path, None, down, stop_at=stop_at)
    assert len(starts) == 5
    assert stop_at <= end <= stop_at + run_bot.WAIT_STEP_S + 1e-6
    assert log.rstrip().endswith("STOP file present; not starting the bot")


def test_dn_quiet_log_kill_keeps_its_5_s(tmp_path, monkeypatch):
    def bot(n, ft):
        if n <= 3:
            return down(n, ft)
        if n == 4:
            ft.t += 200.0
            return "killed (quiet log)"
        return 0

    starts, end, log = dn_harness(monkeypatch, tmp_path, None, bot)
    assert gaps(starts) == [75.0, 75.0, 105.0, 205.0]


def test_dn_a_long_run_resets_the_back_off(tmp_path, monkeypatch):
    def bot(n, ft):
        if n == 5:
            ft.t += 700.0
            return 1
        if n == 7:
            return 0
        return down(n, ft)

    starts, end, log = dn_harness(monkeypatch, tmp_path, None, bot)
    assert gaps(starts) == [75.0, 75.0, 105.0, 165.0, 730.0, 75.0]


def test_dn_a_few_crashes_still_restart_after_30_s(tmp_path, monkeypatch):
    starts, end, log = dn_harness(monkeypatch, tmp_path, None, lambda n, ft: down(n, ft) if n < 3 else 0)
    assert gaps(starts) == [75.0, 75.0] and "back-off" not in log


# ------------------------------------------------------------------ run_bot.main()


def test_market_maker_supervisor_backs_off_too(tmp_path, monkeypatch):
    (tmp_path / "logs").mkdir(exist_ok=True)
    ft = FakeTime(tmp_path)
    monkeypatch.setattr(run_bot, "ROOT", tmp_path)
    monkeypatch.setattr(run_bot, "time", ft)

    def no_config(*a, **k):
        raise FileNotFoundError("config.yaml")

    monkeypatch.setattr(cfgmod, "load_config", no_config)
    monkeypatch.setattr(singleton, "acquire", lambda *a, **k: True)
    monkeypatch.setattr(run_bot.subprocess, "Popen", FakePopen)
    starts = []

    def watch(mode, p):
        starts.append(ft.t)
        return down(len(starts), ft) if len(starts) < 7 else 0

    monkeypatch.setattr(run_bot, "watch", watch)
    monkeypatch.setattr(sys, "argv", ["run_bot.py", "--mode", "paper"])
    assert run_bot.main() == 0
    assert gaps(starts) == [75.0, 75.0, 105.0, 165.0, 345.0, 345.0]
    assert max(ft.naps) <= run_bot.WAIT_STEP_S
    log = (tmp_path / "logs" / "supervisor-paper.log").read_text(encoding="utf-8")
    assert "waiting 120 s before the next start" in log
