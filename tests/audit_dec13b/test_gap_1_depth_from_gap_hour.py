"""gap-1 (13 Dec audit 5): the first read of settled funding after a start reaches the rule's window before the oldest
restored gap_hour, also where no funding hour was restored (paper without paper.resume), and says so in the log when
Lighter's 750-hour limit cuts it short. A short stop reads what it read before. Paper legs and a fake clock only."""
from __future__ import annotations

import logging
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # tests/ (dn_fixtures, test_dn_gap)

from dn_fixtures import Clock, build_pair                            # noqa: E402
from test_dn_gap import HOUR0, gap_cfg                               # noqa: E402

from lbot.dn_app import DnApp                                        # noqa: E402

H = 3600


def _app(tmp_path):
    cfg = gap_cfg(tmp_path, {"BTC": 1}, window_h=48, lead=6)
    ctl, *_ = build_pair(tmp_path, Clock(float(HOUR0) + 20.0), cfg, carry=0.0)
    return types.SimpleNamespace(ctl=ctl, cfg=cfg)


def test_gap_hour_alone_sets_the_depth_when_no_funding_hour_came_back(tmp_path):
    app = _app(tmp_path)
    assert app.ctl._funding_hour is None
    app.ctl.gap_hour = {"BTC": HOUR0 - 300 * H}
    assert DnApp._settled_depth(app, HOUR0) == 300 + 48 + 2


def test_a_short_stop_reads_what_it_read_before(tmp_path):
    app = _app(tmp_path)
    app.ctl.gap_hour = {"BTC": HOUR0 - 2 * H}
    app.ctl._funding_hour = HOUR0 // H - 2
    assert DnApp._settled_depth(app, HOUR0) == 48 + 168 + 2


def test_the_750_hour_cap_stays_and_is_said_once(tmp_path, caplog):
    app = _app(tmp_path)
    app.ctl.gap_hour = {"BTC": HOUR0 - 1000 * H}
    with caplog.at_level(logging.WARNING, logger="lbot.dn.app"):
        assert DnApp._settled_depth(app, HOUR0) == 750
        assert DnApp._settled_depth(app, HOUR0) == 750
    said = [r for r in caplog.records if "at most 750" in r.getMessage()]
    assert len(said) == 1 and "1050 h" in said[0].getMessage()
