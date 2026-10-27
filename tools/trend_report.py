"""Write the trend paper run's report now (the runner also writes it every Monday 00:30 UTC).

    .venv\\Scripts\\python.exe tools\\trend_report.py [--folder logs/trend-paper] [--bands backtest-data/trend/expected-bands.json]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lbot.trend_report import BANDS, write_report  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default=str(ROOT / "logs" / "trend-paper"))
    ap.add_argument("--bands", default=str(BANDS))
    a = ap.parse_args()
    out = write_report(a.folder, a.bands)
    print(out.read_text(encoding="utf-8"))
    print("wrote", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
