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

    def write(self, kind: str, **data) -> None:
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        if day != self._day:
            if self._fh:
                self._fh.close()
            self._fh = open(self.folder / f"{self.prefix}-{day}.jsonl", "a", encoding="utf-8",
                            buffering=1)
            self._day = day
        rec = {"t": round(time.time(), 3), "kind": kind, **data}
        self._fh.write(scrub(json.dumps(rec, default=str)) + "\n")

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
