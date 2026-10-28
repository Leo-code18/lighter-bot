"""Multi-day order-flow recording and daily replay, one small background process.

PUBLIC DATA ONLY: the recorder reads public Lighter-RH and Binance feeds; the daily job replays files. No orders, no
accounts, no keys. Everything runs at BELOW-NORMAL priority and is small (recorder about 50 MB, daily replay about
100 MB), so the live bot keeps priority.

Per UTC day (segment): `root/<YYYY-MM-DD>/` holds the raw recording (recorder restarted if it dies; a laptop sleep
shows up as a gap that the replay skips). At 00:00 UTC the segment is closed and `orderflow_daily.py day` replays it
with the alpha model fitted on the previous day (out of sample), writing `research/daily/<YYYY-MM-DD>.json` and the
next model. One analysis at a time.

  start:   .venv\\Scripts\\python.exe tools\\orderflow_supervisor.py --days 7
  stop:    create the file  logs\\orderflow-days\\STOP-SUPERVISOR  (the recorder finishes cleanly; a running analysis is
           left to end on its own)
  status:  logs\\orderflow-days\\status.json
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = ROOT / ".venv" / "Scripts" / "python.exe"
BELOW_NORMAL = 0x00004000
NO_WINDOW = 0x08000000


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def next_midnight(t: datetime) -> datetime:
    return (t + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def spawn(args: list[str], log: Path, low: bool = True) -> subprocess.Popen:
    """The recorder is light and runs below-normal. Analysis jobs run at normal priority but cap themselves at half a
    core (--duty): a below-normal job is starved to a few percent of a core while the machine is busy."""
    f = open(log, "ab")
    return subprocess.Popen([str(PY), *args], cwd=str(ROOT), stdout=f, stderr=subprocess.STDOUT,
                            creationflags=(BELOW_NORMAL if low else 0) | NO_WINDOW)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT / "logs" / "orderflow-days"))
    ap.add_argument("--days", type=float, default=7.0)
    ap.add_argument("--results", default=str(ROOT / "research" / "daily"))
    ap.add_argument("--bootstrap-model", default=None, help="model fitted on earlier data, used for the first day")
    ap.add_argument("--markets", default="BTC,ETH,SOL")
    ap.add_argument("--deadline", default=None, help="absolute UTC end (ISO, e.g. 2026-11-03T06:22:47); overrides --days so a restart keeps the original end")
    a = ap.parse_args()
    root, results = Path(a.root), Path(a.results)
    models = root / "models"
    for d in (root, results, models):
        d.mkdir(parents=True, exist_ok=True)
    log = open(root / "supervisor.log", "a", buffering=1, encoding="utf-8")   # pythonw has no console: keep a trace
    sys.stdout = sys.stderr = log
    stop_file = root / "STOP-SUPERVISOR"
    deadline = (datetime.fromisoformat(a.deadline).replace(tzinfo=timezone.utc) if a.deadline
                else utcnow() + timedelta(days=a.days))
    rec: subprocess.Popen | None = None
    rec_day: str | None = None
    ana: subprocess.Popen | None = None
    ana_day: str | None = None
    pending: list[str] = []
    done: set[str] = {p.stem for p in results.glob("*.json")}
    last_status = 0.0
    restarts = 0
    for d in sorted(p for p in root.iterdir() if p.is_dir() and p.name != "models"):
        if (d / "DONE").exists() and d.name not in done and d.name not in pending:
            pending.append(d.name)                                # closed earlier, never analysed (supervisor restart)
    print(f"supervisor up, until {deadline:%Y-%m-%d %H:%M} UTC, root {root}", flush=True)
    while True:
        now = utcnow()
        stopping = stop_file.exists() or now >= deadline
        # ---- recorder
        if rec is not None and rec.poll() is not None:
            print(f"{utcnow():%Y-%m-%d %H:%M:%S} UTC recorder for {rec_day} exited with code {rec.returncode}", flush=True)
            rec = None
            rec_end = datetime.strptime(rec_day, "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)
            if not stopping and utcnow() < rec_end - timedelta(seconds=90):
                restarts += 1                                    # died early: same day directory, appended
                time.sleep(5)
        day = now.strftime("%Y-%m-%d")
        if rec is not None and rec_day != day:                   # rolled over midnight: the recorder is told to end
            (root / rec_day / "STOP-REC").touch()
            try:
                rec.wait(timeout=120)
            except subprocess.TimeoutExpired:
                rec.terminate()
            rec = None
        if rec is None and rec_day and rec_day != day and (root / rec_day).exists():
            (root / rec_day / "DONE").touch()
            if rec_day not in done and rec_day not in pending:
                pending.append(rec_day)
        if rec is None and not stopping:
            ddir = root / day
            ddir.mkdir(parents=True, exist_ok=True)
            for stale in ddir.glob("STOP-REC"):
                stale.unlink()
            hours = max(0.01, (next_midnight(utcnow()) - utcnow()).total_seconds() / 3600.0)
            rec = spawn(["tools/orderflow_record.py", "--hours", f"{hours:.4f}", "--out", str(ddir),
                         "--rh-markets", a.markets, "--tx-markets", ""], ddir / "recorder.log")
            rec_day = day
        if stopping and rec is not None:
            (root / rec_day / "STOP-REC").touch()
            try:
                rec.wait(timeout=60)
            except subprocess.TimeoutExpired:
                rec.terminate()
            rec = None
            (root / rec_day / "DONE").touch()
            if rec_day not in done and rec_day not in pending:
                pending.append(rec_day)
        if a.bootstrap_model and not (models / "latest.json").exists() and Path(a.bootstrap_model).exists():
            shutil.copy(a.bootstrap_model, models / "latest.json")
        # ---- analysis, one at a time
        if ana is not None and ana.poll() is not None:
            if ana.returncode == 0 and (results / f"{ana_day}.json").exists():
                done.add(ana_day)
                nm = models / f"next-{ana_day}.json"
                if nm.exists():
                    shutil.copy(nm, models / "latest.json")
            else:
                print(f"analysis of {ana_day} failed (exit {ana.returncode}); see {root / ana_day / 'daily.log'}", flush=True)
                done.add(ana_day)                                # do not loop forever on a broken day
            ana = None
        if ana is None and pending and (models / "latest.json").exists():
            ana_day = pending.pop(0)
            ddir = root / ana_day
            hrs_ok = (ddir / "rh.jsonl.gz").exists() and (ddir / "rh.jsonl.gz").stat().st_size > 2_000_000
            if hrs_ok:
                model_in = models / f"in-{ana_day}.json"
                shutil.copy(models / "latest.json", model_in)
                ana = spawn(["tools/orderflow_daily.py", "day", str(ddir), str(results / f"{ana_day}.json"),
                             "--model", str(model_in), "--next-model", str(models / f"next-{ana_day}.json"),
                            "--duty", "0.5"], ddir / "daily.log", low=False)
            else:
                done.add(ana_day)
        if time.time() - last_status > 60:
            last_status = time.time()
            (root / "status.json").write_text(json.dumps({
                "now_utc": utcnow().isoformat(timespec="seconds"), "deadline_utc": deadline.isoformat(timespec="seconds"),
                "recording_day": rec_day if rec is not None else None, "recorder_restarts": restarts,
                "analysing": ana_day if ana is not None else None, "pending": pending, "done": sorted(done),
                "stopping": stopping}))
        if stopping and rec is None and ana is None and not pending:
            break
        time.sleep(10)
    print("supervisor done", flush=True)


if __name__ == "__main__":
    try:
        main()
    except BaseException:  # noqa: BLE001  (a silent death hid the cause once: leave the traceback in supervisor.log)
        import traceback
        traceback.print_exc()
        sys.stderr.flush()
        raise
