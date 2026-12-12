"""Append-only JSONL journal, one file per UTC day (copied from predictions-cup-bot Executor.Journal).

Every line passes through config.scrub() so a registered secret can never reach disk."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import scrub


class Journal:
    def __init__(self, folder: str | Path, prefix: str = "events"):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.prefix = prefix
        self._day = None
        self._fh = None
        # 13 Dec audit, disk-1: lines lost to a failed write (a full disk), and since when writes fail (None while
        # they work). The controller refuses new entries while `down` and says so; nothing else stops.
        self.dropped = 0
        self.failed_at: float | None = None
        self.last_error: str | None = None

    @property
    def down(self) -> bool:
        return self.failed_at is not None

    def write(self, kind: str, **data) -> None:
        """Never raises on a write error (13 Dec audit, disk-1): the journal is written in the middle of the order
        plumbing, after the venue took an order and before the bot records it as its own, so an OSError (ENOSPC)
        here left orders untracked and new ones piled up next to them. The line is dropped and counted, the file
        is reopened on the next write, and the first write that works clears the failure."""
        rec = {"t": round(time.time(), 3), "kind": kind, **data}
        line = scrub(json.dumps(rec, default=str)) + "\n"
        try:
            day = datetime.now(timezone.utc).strftime("%Y%m%d")
            if day != self._day or self._fh is None:
                self._close_quietly()
                self._fh = open(self.folder / f"{self.prefix}-{day}.jsonl", "a", encoding="utf-8",
                                buffering=1)
                self._day = day
            self._fh.write(line)
        except OSError as e:
            self.dropped += 1
            self.last_error = str(e)
            if self.failed_at is None:
                self.failed_at = time.time()
            self._close_quietly()                    # a fresh open next time: the disk may have room again
            return
        self.failed_at = None

    def _close_quietly(self) -> None:
        fh, self._fh, self._day = self._fh, None, None
        if fh:
            try:
                fh.close()                           # (its flush can fail again on a full disk)
            except Exception:  # noqa: BLE001
                pass

    def close(self) -> None:
        self._close_quietly()                        # disk-1: nor at shutdown
