"""13 Dec audit, round 3, angle "noted": a HELD market whose book has one side empty has no mid (Book.mid is None),
and Leg.gross values it at `(self.mid(s) or 0.0)`, i.e. $0. Every cap that adds up a leg's markets from Leg.gross or
the gate's _worst_abs_usd (v.mark(sym) or 0.0) then reads that leg lighter than it is: the entry blockers
hedge-leverage and event-leverage, the entry floor proj_liq_pct, and the core gate's max-gross and leverage-cap.
Since jrnl-1 (c9979b1) a one-sided book no longer takes its venue down, so entries on the leg's OTHER markets go on
while it lasts. Paper exchanges and fake feeds only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                # noqa: E402


def put(ex, positions):
    ex.restore({"capital": ex.capital, "pos": {s: {"size": u, "avg_px": px, "n_fills": 1}
                                                for s, (u, px) in positions.items()}})


def test_a_held_market_with_a_one_sided_hedge_book_does_not_count_in_the_hedge_leverage_check(tmp_path):
    """The hedge leg ($1,000 at dn.leverage 3x) is short $2,800 of SOL. An entry of 0.006 BTC ($480) would take it to
    3.28x: entry_blockers says 'hedge-leverage'. The SOL hedge book then loses its bids for a moment: the same entry
    reads 0.48x and the blocker is gone, although nothing held has changed."""
    clock = Clock()
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, make_cfg(tmp_path))
    put(tx, {"SOL": (28.0, 100.0)})
    put(hl, {"SOL": (-28.0, 100.1)})
    units = 0.006
    before = ctl.entry_blockers("BTC", units)
    assert "hedge-leverage" in before, f"setup: the entry is over the hedge leg's leverage ({before})"
    sp = hlf.specs["SOL"]
    hlf.books["SOL"].snapshot({"bids": [], "asks": [{"price": f"{100.12:.{sp.price_dec}f}", "size": "50.00"}],
                               "nonce": 10_000}, clock())        # SOL on the hedge venue: no bids for a moment
    assert hlf.books["SOL"].mid is None and ctl.venue_up(ctl.hl), "setup: one-sided, the venue stays up (jrnl-1)"
    gross = sum(abs(hl.pos_units(s)) * (hlf.books[s].mid or 0.0) for s in ctl.markets)
    after = ctl.entry_blockers("BTC", units)
    # 13 Dec audit 6, noted-7: the lead's fix fails closed under its own name ("held-no-mark": a held market with no
    # mark), as the fix hint proposed, rather than re-valuing the leg; either name blocks the entry
    assert "hedge-leverage" in after or "held-no-mark" in after, (
        f"with SOL's hedge book one-sided the hedge leg's gross reads ${gross:,.0f} instead of about $2,800 and the "
        f"BTC entry is no longer blocked: {after}")
