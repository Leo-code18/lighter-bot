"""Audit 12 Dec (b), area "clock", finding clock-4 only: copied from tests/audit_dec12b/test_clock_epoch.py (the
one test of that finding, with the constants it needs)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_gap)

from test_dn_gap import HOUR0                                       # noqa: E402
from lbot.strategies.delta_neutral import epoch_start               # noqa: E402
from lbot.strategies.dn_report import analyse                       # noqa: E402

E = int(epoch_start(HOUR0) + 7 * 86400)    # a Monday 00:00 UTC (18 Jan 2027), 64 h after the test clock's hour
OLD = E - 7 * 86400                        # the epoch that ends at E


def test_clock_4_the_report_shows_the_newest_ledger_not_the_last_finished_week():
    """`python -m lbot.dn report` prints legging_cost, avg_oi_usd and cost_usd from `last_ledger`. HEAD takes
    (all `ledger` records) + (all `epoch` records) and the last of that list: once one week has ended, the report
    shows that finished week's numbers forever, not the current ledger."""
    recs = [
        {"kind": "ledger", "t": OLD + 3600.0, "epoch": OLD, "cost_usd": 1.0},
        {"kind": "epoch", "t": E + 1.0, "epoch": OLD, "cost_usd": 9.0},
        {"kind": "ledger", "t": E + 300.0, "epoch": E, "cost_usd": 0.5},
        {"kind": "ledger", "t": E + 86400.0, "epoch": E, "cost_usd": 4.0},
    ]
    last = analyse(recs)["last_ledger"]
    assert last["epoch"] == E and last["cost_usd"] == 4.0, f"report shows {last}"
