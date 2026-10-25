"""One bot per mode per machine: a named Windows mutex that the OS frees when its process dies.

(Copied from predictions-cup-bot, mutex names changed.) Two bots on one account would double every
order, so a run refuses to start while another process holds the mutex, whoever launched it
(supervisor, terminal, by hand). Live and testnet have their own names so a testnet run can never
block, or be mistaken for, the live bot.
"""
from __future__ import annotations

import sys

BOT = {"live": "Global\\lbot-live-bot", "testnet": "Global\\lbot-testnet-bot",
       "paper": "Global\\lbot-paper-bot"}
SUPERVISOR = {"live": "Global\\lbot-live-supervisor", "testnet": "Global\\lbot-testnet-supervisor",
              "paper": "Global\\lbot-paper-supervisor"}
_ERROR_ALREADY_EXISTS = 183
_ERROR_ACCESS_DENIED = 5
_SYNCHRONIZE = 0x00100000
_held: list[int] = []        # handles stay open for the life of the process


def _kernel32():
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    k.OpenMutexW.restype = ctypes.c_void_p
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    return k, ctypes


def acquire(name: str, fail_closed: bool = False) -> bool:
    """True when this process now holds `name`; False when another holder exists. `Global\\` names are
    machine-wide (every logon session, RDP included). If the call itself fails: access denied means a
    holder exists (an elevated process made it); anything else returns `not fail_closed` (paper bots
    run anyway, testnet/live bots refuse)."""
    if sys.platform != "win32":
        return True
    k, ctypes = _kernel32()
    h = k.CreateMutexW(None, False, name)
    if not h:
        if ctypes.get_last_error() == _ERROR_ACCESS_DENIED:
            return False
        return not fail_closed
    if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
        k.CloseHandle(h)
        return False
    _held.append(h)
    return True


def held_elsewhere(name: str) -> bool:
    """True when some process holds `name` (for the supervisor, which never takes BOT)."""
    if sys.platform != "win32":
        return False
    k, ctypes = _kernel32()
    h = k.OpenMutexW(_SYNCHRONIZE, False, name)
    if not h:
        # access denied means it exists but belongs to an elevated process: held (as in acquire())
        return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
    k.CloseHandle(h)
    return True
