"""rev2 (13 Dec, review of 4ac595b), angle b: "hedge-no-book" in exit_blockers holds an exit with no end and no word.

4ac595b hard-blocks every primary exit of a market whose hedge book has no mid (csafe-2). That is the right call for
the order itself, but it has no end (no bound like the urgent trim's, no outage flatten since c9979b1 keeps the venue
up) and nothing says it: _execute returns on a blocker without a log line, the status line names venues that are down
but not a market's one-sided hedge book, and `plan` shows no blockers. Before c9979b1 the same book read as the
hedge venue down: "down:hedge" in every status line, and the outage flatten after an hour.

What it holds: a console `exit`, an exit made by a turn of the hourly rule, a carry exit, a non-urgent deleverage trim
(that one escalates), on the market whose hedge book stays one-sided (a weekend stock perp's quote pulled for hours).
The operator who typed `exit` sees the position stay, a status line that reads healthy, and no reason.

Paper exchanges and a fake clock only."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg, step                   # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan                         # noqa: E402

H = 3600.0


def _one_sided(feed, sym, bid, size=50.0):
    sp = feed.specs[sym]
    feed._n += 1
    feed.books[sym].snapshot({"bids": [{"price": f"{bid:.{sp.price_dec}f}", "size": f"{size:.{sp.size_dec}f}"}],
                              "asks": [], "nonce": feed._n}, feed.clock())
    feed.last_msg = feed.clock()


async def test_rev2_a_console_exit_held_by_a_one_sided_hedge_book_is_said(tmp_path, caplog):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    for ex, u in ((tx, 0.003), (hl, -0.003)):
        ex.restore({"capital": ex.capital, "pos": {"BTC": {"size": u, "avg_px": 80000.0, "n_fills": 1}}})
    for s in ctl.markets:
        u = 0.003 if s == "BTC" else 0.0
        ctl.plans[s] = MarketPlan(1 if u else 0, u * 80000.0, u, clock() - 10 * H)
    ctl._plan = lambda now: None
    await step(ctl, clock, txf, hlf, n=3)
    _one_sided(hlf, "BTC", 80090.0)                     # the hedge venue's BTC asks pulled
    ctl.exit_all = True                                 # console `exit`
    caplog.set_level(logging.WARNING, logger="lbot.dn")
    await step(ctl, clock, txf, hlf, s=5.0, n=24 * 6)   # 12 minutes
    assert tx.pos_units("BTC") == 0.003                 # held, as it should be: the hedge could not follow
    said = [r.getMessage() for r in caplog.records if "BTC" in r.getMessage()]
    line = ctl.status_line()
    assert said or "one-sided" in line or "no-book" in line or "down" in line, (
        f"the console exit of BTC has been held for 12 min by 'hedge-no-book' (exit_blockers={ctl.exit_blockers('BTC')}) "
        f"with no log line and a status line that does not say it: {line}")
