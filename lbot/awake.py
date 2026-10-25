"""Keep Windows from IDLE-sleeping while the bot runs (SetThreadExecutionState, released on exit).

A sleeping laptop leaves resting orders on the exchange with nobody watching them (they only die at their
15-minute expiry) and, in paper mode, corrupts the measurements: a paper run on 23 Oct lost four hours
to sleep. This is the standard per-process request media players use; it changes no setting, and a closed
lid or a manual Sleep still sleeps the machine.
"""
from __future__ import annotations

import logging
import sys

log = logging.getLogger("lbot.awake")
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def hold() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ok = ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) != 0
        if ok:
            log.info("idle sleep blocked while the bot runs (lid close / manual sleep still sleep)")
        return ok
    except Exception:  # noqa: BLE001 - never stop the bot over this
        log.warning("could not block idle sleep")
        return False


def release() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    except Exception:  # noqa: BLE001
        pass
