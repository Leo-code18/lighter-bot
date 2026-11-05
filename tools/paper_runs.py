r"""Paper runs to and from GitHub. `logs/` and the run configs are git-ignored (bots append to them every few seconds),
so this copies a point-in-time snapshot of them into the tracked folder `paper-runs/`, and puts it back on another
laptop. See MOVING.md for the whole move.

    .venv\Scripts\python.exe tools\paper_runs.py snapshot            # logs/ -> paper-runs/runs/*.gz, configs -> paper-runs/configs/
    git add paper-runs && git commit -m "paper runs: snapshot" && git push
    .venv\Scripts\python.exe tools\paper_runs.py restore             # on the new laptop, in a fresh clone
    .venv\Scripts\python.exe tools\paper_runs.py hours-until "2026-11-12 16:00"    # --hours for a restarted run (SGT)

In: every file under logs/ except the order-flow capture (logs/orderflow-*, 2.6 GB raw; its results are tracked in
research/) and the console-*.txt copies of the bot logs; every config*.yaml that git ignores. Each file is gzipped
with a fixed header, so an unchanged file gives the same bytes and git stores it once. Append-only files (.jsonl,
.log, .txt, .csv) are cut at their last newline, so a bot writing mid-line never leaves half a record behind.
A file whose text looks like a key is skipped and named. Never in: .env, state/, .venv, *.lnk.
Restore writes nothing that already exists (unless --overwrite) and puts back each file's modified time.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
OUT = "paper-runs"                       # tracked; "runs" not "logs" because .gitignore's `logs/` matches at any depth
MANIFEST = "manifest.json"
SKIP_TOP = ("orderflow",)                # first folder under logs/ starting with this stays local
SKIP_NAME = re.compile(r"^console-.*\.txt$")
APPEND_ONLY = {".jsonl", ".log", ".txt", ".csv"}
SECRET = re.compile(rb"(?i)(private[_-]?key|api[_-]?secret|secret[_-]?key|mnemonic)[\"']?\s*[=:]\s*[\"']?(0x)?[0-9a-z]{16,}")
SGT = dt.timezone(dt.timedelta(hours=8))


# ---------------------------------------------------------------------------------------------------- helpers
def _git(root: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return r.stdout.decode("utf-8", "replace")


def run_configs(root: Path) -> list[Path]:
    """config*.yaml in the bot folder that git does not track (the *.example.yaml files are tracked)."""
    listed = _git(root, "ls-files", "-z")
    tracked = None if listed is None else {p for p in listed.split("\0") if p}
    out = []
    for p in sorted(root.glob("config*.yaml")):
        if tracked is not None and p.name in tracked:
            continue
        if tracked is None and p.name.endswith(".example.yaml"):
            continue
        out.append(p)
    return out


def log_files(root: Path) -> list[Path]:
    logs = root / "logs"
    if not logs.is_dir():
        return []
    out = []
    for p in sorted(logs.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(logs)
        if rel.parts[0].startswith(SKIP_TOP) or SKIP_NAME.match(p.name):
            continue
        out.append(p)
    return out


def snapshot_bytes(p: Path) -> bytes:
    data = p.read_bytes()
    if p.suffix.lower() in APPEND_ONLY and data and not data.endswith(b"\n"):
        cut = data.rfind(b"\n")
        if cut >= 0:
            data = data[:cut + 1]
    return data


def channel_of(root: Path, cfg: Path) -> str:
    """The logs/ folder a paper run of this config writes to (the bots' own naming)."""
    sys.path.insert(0, str(root))
    try:
        if cfg.name.startswith("config.dn"):
            from lbot.strategies.dn_config import channel
            return channel("paper", {"_path": str(cfg)})
        from lbot.config import channel_name, load_config
        return channel_name(load_config(cfg, root=root), "paper")
    except Exception:  # noqa: BLE001 - only labels the index
        return "?"
    finally:
        sys.path.remove(str(root))


def _mb(n: float) -> str:
    return f"{n / 1e6:,.1f}"


def _sgt(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, SGT).strftime("%d %b %H:%M")


def _safe_rel(rel: str, first: str) -> PurePosixPath:
    pp = PurePosixPath(rel)
    if pp.is_absolute() or ".." in pp.parts or not pp.parts or pp.parts[0] != first or ":" in rel:
        raise SystemExit(f"refusing manifest path {rel!r}")
    return pp


# ---------------------------------------------------------------------------------------------------- snapshot
def snapshot(root: Path) -> int:
    out = root / OUT
    man_path = out / MANIFEST
    old = json.loads(man_path.read_text(encoding="utf-8")) if man_path.exists() else {}
    files, configs, skipped = dict(old.get("files") or {}), dict(old.get("configs") or {}), []
    wrote = same = 0

    for p in log_files(root):
        rel = p.relative_to(root).as_posix()                       # logs/<run>/<file>
        st = p.stat()
        gz_rel = f"{OUT}/runs/{p.relative_to(root / 'logs').as_posix()}.gz"
        prev = files.get(rel)
        if prev and prev.get("src_size") == st.st_size and prev.get("mtime") == st.st_mtime and (root / gz_rel).exists():
            same += 1
            continue
        data = snapshot_bytes(p)
        if SECRET.search(data):
            skipped.append(f"{rel}: text looks like a key; not uploaded")
            continue
        dest = root / gz_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(gzip.compress(data, compresslevel=6, mtime=0))
        files[rel] = {"gz": gz_rel, "size": len(data), "src_size": st.st_size, "mtime": st.st_mtime}
        wrote += 1

    (out / "configs").mkdir(parents=True, exist_ok=True)
    for c in run_configs(root):
        data = c.read_bytes()
        if SECRET.search(data):
            skipped.append(f"{c.name}: a line looks like a key; not uploaded (move it by hand)")
            continue
        (out / "configs" / c.name).write_bytes(data)
        configs[c.name] = {"path": f"{OUT}/configs/{c.name}", "mtime": c.stat().st_mtime,
                           "channel": channel_of(root, c)}

    head = (_git(root, "rev-parse", "--short", "HEAD") or "?").strip()
    man = {"snapshot_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "git_head": head,
           "files": dict(sorted(files.items())), "configs": dict(sorted(configs.items())), "skipped": skipped}
    man_path.write_text(json.dumps(man, indent=1) + "\n", encoding="utf-8")
    (out / "README.md").write_text(index_md(root, man), encoding="utf-8")

    raw = sum(e["size"] for e in files.values())
    gz = sum((root / e["gz"]).stat().st_size for e in files.values() if (root / e["gz"]).exists())
    print(f"snapshot: {len(files)} log files ({wrote} written, {same} unchanged), {len(configs)} configs; "
          f"{_mb(raw)} MB raw -> {_mb(gz)} MB in {OUT}/")
    for s in skipped:
        print("  skipped", s)
    print(f"next: git add {OUT} && git commit -m \"paper runs: snapshot\" && git push")
    return 0


def index_md(root: Path, man: dict) -> str:
    runs: dict[str, dict] = {}
    for rel, e in man["files"].items():
        parts = PurePosixPath(rel).parts
        run = parts[1] if len(parts) > 2 else "(top-level bot and supervisor logs)"
        r = runs.setdefault(run, {"n": 0, "raw": 0, "gz": 0, "last": 0.0})
        r["n"] += 1
        r["raw"] += e["size"]
        g = root / e["gz"]
        r["gz"] += g.stat().st_size if g.exists() else 0
        r["last"] = max(r["last"], e["mtime"])
    by_channel: dict[str, list[str]] = {}
    for name, c in man["configs"].items():
        by_channel.setdefault(c["channel"], []).append(name)
    lines = [
        "# Paper runs (snapshot)",
        "",
        f"Snapshot of `logs/` and the run configs at {man['snapshot_utc']} UTC (commit {man['git_head']}), made by "
        "`tools/paper_runs.py snapshot`. Files are gzipped; `tools/paper_runs.py restore` puts them back in `logs/` "
        "and the bot folder. Paper positions start flat every run, so nothing else is needed to restart a run. "
        "The order-flow capture (`logs/orderflow-*`) is not here; its results are in `research/`.",
        "",
        "| Run (logs/ folder) | Config | Files | Raw MB | Stored MB | Last write (SGT) |",
        "|---|---|---|---|---|---|",
    ]
    for run in sorted(runs):
        r = runs[run]
        cfg = ", ".join(f"`{n}`" for n in by_channel.get(run, [])) or "-"
        lines.append(f"| `{run}` | {cfg} | {r['n']} | {_mb(r['raw'])} | {_mb(r['gz'])} | {_sgt(r['last'])} |")
    orphans = sorted(n for ch, ns in by_channel.items() if ch not in runs for n in ns)
    if orphans:
        lines += ["", "Configs with no run folder: " + ", ".join(f"`{n}`" for n in orphans) + "."]
    if man["skipped"]:
        lines += ["", "Skipped (looked like a key): " + "; ".join(man["skipped"]) + "."]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------------- restore
def restore(root: Path, overwrite: bool) -> int:
    out = root / OUT
    man_path = out / MANIFEST
    if not man_path.exists():
        raise SystemExit(f"no {OUT}/{MANIFEST}: pull the repo first (git pull), or snapshot on the old laptop")
    man = json.loads(man_path.read_text(encoding="utf-8"))
    plan = [(_safe_rel(rel, "logs"), e) for rel, e in man.get("files", {}).items()]          # validate all first
    cplan = []
    for name, c in man.get("configs", {}).items():
        if "/" in name or "\\" in name or not re.fullmatch(r"config[\w.-]*\.yaml", name):
            raise SystemExit(f"refusing config name {name!r}")
        cplan.append((name, c))
    wrote = kept = 0
    for pp, e in plan:
        dest = root.joinpath(*pp.parts)
        if dest.exists() and not overwrite:
            kept += 1
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".restore-tmp")
        with gzip.open(root / e["gz"], "rb") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        os.replace(tmp, dest)
        os.utime(dest, (e["mtime"], e["mtime"]))
        wrote += 1
    cw = ck = 0
    for name, c in cplan:
        dest = root / name
        if dest.exists() and not overwrite:
            ck += 1
            continue
        shutil.copyfile(root / c["path"], dest)
        os.utime(dest, (c["mtime"], c["mtime"]))
        cw += 1
    print(f"restore from the {man['snapshot_utc']} UTC snapshot: {wrote} log files written, {kept} already there "
          f"(kept); {cw} configs written, {ck} already there (kept)")
    if kept or ck:
        print("  existing files were left alone; --overwrite replaces them with the snapshot")
    print("next: MOVING.md, step 'Restart the runs'")
    return 0


def hours_until(when: str) -> int:
    end = dt.datetime.strptime(when, "%Y-%m-%d %H:%M").replace(tzinfo=SGT)
    h = (end - dt.datetime.now(SGT)).total_seconds() / 3600
    print(f"{max(h, 0):.1f}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("snapshot", help="logs/ and run configs -> paper-runs/")
    r = sub.add_parser("restore", help="paper-runs/ -> logs/ and run configs")
    r.add_argument("--overwrite", action="store_true", help="replace files that already exist")
    h = sub.add_parser("hours-until", help="hours from now to a Singapore time, for --hours / --paper-hours")
    h.add_argument("when", help='"YYYY-MM-DD HH:MM" in SGT')
    a = ap.parse_args(argv)
    root = a.root.resolve()
    if a.cmd == "snapshot":
        return snapshot(root)
    if a.cmd == "restore":
        return restore(root, a.overwrite)
    return hours_until(a.when)


if __name__ == "__main__":
    sys.exit(main())
