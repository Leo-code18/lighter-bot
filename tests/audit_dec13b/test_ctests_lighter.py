"""13 Dec audit b, angle "ctests": mutation check of tonight's Lighter adapter fixes (8c1133b). Each test PASSES on
the current code and pins one rule that no existing test noticed when it was undone (mutation named in each
docstring). Offline: the fake signer and REST of tests/audit_dec13/test_race_rest_reconcile.py; nothing signs,
nothing goes on the network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audit_dec13"))

from lbot.orders import Modify, Place, _mint                              # noqa: E402
from test_race_rest_reconcile import _Rest, _Signer, _ex, _resting, _ws_fill   # noqa: E402


class _CountingSigner(_Signer):
    def __init__(self):
        self.sent = 0

    async def send(self, signed):
        self.sent += len(signed)
        return {"code": 200, "message": "ok"}


@pytest.mark.asyncio
async def test_ctests_a_rest_read_the_socket_overtook_never_wins_even_after_a_long_disagreement(feed, cfg, clock,
                                                                                               tmp_path):
    """Mutation lx_moved_never_wins: `(not moved and (` -> `(True and (` in _adopt_rest_position survived (race-1:
    "A read the socket overtook never wins"). After 3 x reconcile_s of disagreement, a REST answer read while a fill
    moved the socket's position must not overwrite the newer socket figure with its older one."""
    rest = _Rest()
    ex = _ex(feed, cfg, clock, tmp_path, rest)
    ex.positions["BTC"] = 0.01000
    ex._ws_connected, ex._ws_rx_at = True, clock()                # the account socket is up (not live-5's quiet case)
    rest.answers.append(0.00800)                                  # poll 1: a disagreement, nothing moving
    await ex.reconcile()
    assert ex.positions["BTC"] == pytest.approx(0.01000)
    clock.advance(3 * float(cfg["limits"]["reconcile_s"]) + 1.0)
    rest.answers.append(0.00800)                                  # poll 2, 3 x reconcile_s later: a fill lands
    rest.during = lambda: _ws_fill(ex, 0.01200, 1, 0.00200, clock)   # on the socket while the answer travels
    await ex.reconcile()
    assert ex.positions["BTC"] == pytest.approx(0.01200), \
        f"REST's answer, older than the socket's fill, overwrote the position: {ex.positions['BTC']:.5f}"


@pytest.mark.asyncio
async def test_ctests_after_52002_a_modify_of_an_opening_order_is_refused_before_it_is_signed(feed, cfg, clock,
                                                                                             tmp_path):
    """Mutation lx_precheck_modify: the Modify half of live-1's rule (`getattr(self.orders.get(op.cid),
    "reduce_only", False)` -> True) survived. After 52002 a Modify of a resting non-reduce-only order is refused in
    _precheck; a cancel of it still goes."""
    from lbot.orders import Cancel
    ex = _ex(feed, cfg, clock, tmp_path, _Rest())
    ex.signer = _CountingSigner()
    _resting(ex, 11, clock, is_ask=False, price=79900.0)
    ex.fatal = "Standard trading limit reached"
    rep = await ex.submit([_mint(Modify("BTC", 11, 79950.0, 0.002))])
    assert rep.results[0].detail == "fatal-reduce-only" and ex.signer.sent == 0
    rep = await ex.submit([_mint(Cancel("BTC", 11))])
    assert rep.results[0].ok and ex.signer.sent == 1


@pytest.mark.asyncio
async def test_ctests_an_old_52002_does_not_cut_a_long_reduce_only_batch_short(feed, cfg, clock, tmp_path):
    """Mutation lx_submit_fatal0: `if rep.rate_limited or (self.fatal and not fatal0):` -> `... or self.fatal:`
    survived (live-1: `fatal` stays set; only a 52002 in THIS submit skips the rest). With the account already
    reduce-only, a flatten of more than 12 reduce-only orders must send all of them, not the first chunk only."""
    ex = _ex(feed, cfg, clock, tmp_path, _Rest())
    ex.signer = _CountingSigner()
    ex.fatal = "Standard trading limit reached"
    ops = [_mint(Place("BTC", True, 79990.0, 0.001, 100 + i, "ioc", True, "unwind")) for i in range(13)]
    rep = await ex.submit(ops)
    assert [r.detail for r in rep.results if not r.ok] == [] and ex.signer.sent == 13
