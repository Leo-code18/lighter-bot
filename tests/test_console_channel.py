"""The console file channel of a paper bot is on whenever stdin is not a real terminal.

The supervisors start a windowless bot with stdin on the NUL device, and Windows reports NUL as a tty. A paper bot
started from its shortcut therefore took NUL for a terminal, opened no file channel, and `lbot.ctl` could not reach
it (found 29 Nov 2026: `ctl status` answered "the bot stopped reading the file" against a healthy paper run)."""
import os
import subprocess
import sys
from types import SimpleNamespace

from lbot import console


def app(mode="paper", file=True):
    return SimpleNamespace(cfg={"console": {"file": file}}, mode=mode)


def test_the_null_device_is_not_a_terminal(monkeypatch):
    with open(os.devnull) as nul:                         # what stdin=subprocess.DEVNULL gives the bot
        monkeypatch.setattr(sys, "stdin", nul)
        assert not console._stdin_is_terminal()
        assert console.file_channel_wanted(app())


def test_a_supervised_paper_bot_gets_the_file_channel():
    """End to end, as the supervisors start it: a child process with stdin=DEVNULL."""
    code = ("from types import SimpleNamespace as N; from lbot import console; "
            "print(console.file_channel_wanted(N(cfg={'console': {'file': True}}, mode='paper')))")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-c", code], cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    assert r.stdout.strip() == "True", r.stderr


def test_off_windows_isatty_alone_decides(monkeypatch):
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True, fileno=lambda: 0))
    assert console._stdin_is_terminal(windows=False)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False, fileno=lambda: 0))
    assert not console._stdin_is_terminal(windows=False) and not console._stdin_is_terminal(windows=True)


def test_a_real_terminal_keeps_stdin_for_a_paper_bot_only(monkeypatch):
    monkeypatch.setattr(console, "_stdin_is_terminal", lambda: True)
    assert not console.file_channel_wanted(app())                           # typed commands: no file channel
    assert console.file_channel_wanted(app("testnet")) and console.file_channel_wanted(app("live"))
    assert not console.file_channel_wanted(app("live", file=False))         # console.file: false switches it off


def test_a_missing_or_closed_stdin_means_the_file_channel(monkeypatch):
    monkeypatch.setattr(sys, "stdin", None)                                 # pythonw has none
    assert console.file_channel_wanted(app())

    def closed():
        raise ValueError("I/O operation on closed file")

    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=closed))
    assert console.file_channel_wanted(app())
