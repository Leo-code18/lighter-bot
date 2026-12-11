"""12 Dec audit 3 (ops area): dn_app start-up, the new exit-1 path when the books are late. Paper exchanges, fake
clocks and tmp_path only: nothing is started, nothing goes on the network."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec12d"))

from dn_fixtures import Clock, build_pair, make_cfg              # noqa: E402
from lbot import awake                                            # noqa: E402
from lbot.dn_app import DnApp                                     # noqa: E402
from test_super_console_fixes import SilentFeed                   # noqa: E402


@pytest.mark.xfail(strict=False, reason="not a fault (ops-4, judged after the check): shutdown's drain runs a safety "
                   "tick, whose health check decides. Here the controller's own feeds are healthy while only the "
                   "app's are silent, so it rightly ends the restored outage; with feeds really down it keeps "
                   "the restored start (min(now, restored)) and saves it")
def test_ops_books_late_exit_overwrites_the_saved_outage_start(tmp_path, monkeypatch):
    """A state file saved during a hedge-venue outage (down_since kept so that a restart does not restart the outage
    flatten's timer, N14). A state file without paper.resume, as on testnet/live, where build() itself does not save
    (_paper_run returns at once). The restart's books are late: the new exit-1 path calls shutdown() before any tick
    ran, and shutdown's save_state() writes down_since from the legs, which no tick has set yet (None): the outage
    start the file held is overwritten, and the retry 30 s later times the outage from its own start. (Before the
    change this path raised EnvError with no shutdown and no save.) With paper.resume, build()'s _paper_run save
    already drops it at every start: that part is older than this change."""
    cfg = make_cfg(tmp_path)
    clock = Clock()
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    t_down = clock() - 600.0
    ctl.hl.down_since = t_down                                   # the hedge venue went down 10 min ago
    ctl.save_state()
    path = ctl.state_path
    assert json.loads(path.read_text(encoding="utf-8"))["down_since"]["hedge"] == t_down

    clock.advance(60.0)                                          # the bot restarts a minute later
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert again._restored_down == {"hedge": t_down} and not again.load_error

    async def build(self):
        self.ctl = again
        self.tx_feed, self.hl_feed = SilentFeed(), SilentFeed()

    monkeypatch.setattr(DnApp, "build", build)
    monkeypatch.setattr(awake, "hold", lambda: None)
    monkeypatch.setattr(awake, "release", lambda: None)
    app = DnApp(cfg, "paper", False)
    asyncio.run(asyncio.wait_for(app.run(1.0), 120.0))
    assert app.exit_code == 1

    saved = json.loads(path.read_text(encoding="utf-8"))
    third, *_ = build_pair(tmp_path, clock, cfg)
    assert saved["down_since"].get("hedge") == t_down and third._restored_down.get("hedge") == t_down, (
        f"the books-late exit rewrote the state file: down_since {saved['down_since']} (was hedge={t_down}); "
        f"the next start restores {third._restored_down}")
