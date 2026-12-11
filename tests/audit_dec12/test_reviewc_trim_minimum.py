"""Review of the hedge-4 / gaprule-1 / gaprule-2 / dust fixes (12 Dec, reviewer C).

hedge-4 took the 5% padding off min_base. That padding was also the slack that kept a deleverage trim's cut, which
_apply_trim makes EXACTLY one minimum order (|u| - keep == mn, whole TxFlow steps), above the minimum that _execute
checks it against. Without it the cut, rebuilt in _execute as goal - cur = (|u| - mn) - |u|, is a float hair under
the minimum for many position sizes, so _execute takes its "under the minimum" branch and sends nothing: the maker
trim never rests (it only goes through once the delever turns urgent and _unwind sends an IOC, or it stalls)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))      # tests/ (dn_fixtures, test_dn_pair_step, ...)
sys.path.insert(0, str(Path(__file__).resolve().parent))          # tests/audit_dec12

from dn_fixtures import LIGHTER_SPECS, Clock, build_pair          # noqa: E402
from test_dn_pair_step import one_market                           # noqa: E402
from test_hot_fix_dec12 import held_by_hand, spy                   # noqa: E402
from lbot.orders import Place                                      # noqa: E402
from lbot.strategies.delta_neutral import MarketPlan               # noqa: E402


@pytest.fixture
def clock():
    return Clock()


# 0.0005 .. 0.0012 BTC: a 5% cut is under the minimum (the hedge's min_base 0.0002, $12 to $16 here, over the $11
# hedge.min_usd), so the trim cuts exactly 0.0002. Several of these sizes leave goal - cur = -0.00019999999999999998,
# and at most mids (87% of x.x5 mids from 60,000 to 90,000) that times the mid is under 0.0002 times the mid.
# (At the fixture's own 80,000.05 the product happens to round to the same float, which is why the edited
# test_dn_lighter a5_m3 passes.)
@pytest.mark.parametrize("u0", [0.0005, 0.0006, 0.0007, 0.0008, 0.0009, 0.0010, 0.0011, 0.0012])
@pytest.mark.parametrize("bid", [80000.0, 60000.0, 75000.6])
async def test_reviewc_a_maker_trim_of_exactly_one_minimum_order_is_sent(tmp_path, clock, u0, bid):
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, one_market(tmp_path), hedge_specs=LIGHTER_SPECS)
    txf.set("BTC", bid, bid + 0.1)
    hlf.set("BTC", bid + 90.0, bid + 91.0)
    ctl._plan = lambda now: None
    held_by_hand(ctl, tx_ex, hl_ex, clock, u0, -u0)                 # hedged: no naked leg
    ctl.plans["BTC"] = MarketPlan(1, u0 * bid, u0, clock() - 1e6)
    assert ctl._apply_trim(0.95, "review: delever x0.95", clock()) == 1
    assert u0 - ctl.plans["BTC"].units == pytest.approx(0.0002)    # one minimum order: the hedge's min_base
    ctl.delever = {"t": clock(), "r": 0.95, "urgent": False, "cost0": 0.0, "usd0": 0.0}   # a maker trim under way
    sent = spy(ctl)
    await ctl._execute("BTC", clock())
    places = [op for name, op in sent if name == ctl.tx.name and isinstance(op, Place)]
    assert places, (f"u0 {u0}: the trim cut {u0 - ctl.plans['BTC'].units!r} was planned but no order was sent "
                    f"(goal - cur = {ctl.goal_units('BTC') - tx_ex.pos_units('BTC')!r})")
    assert places[0].is_ask and places[0].reduce_only and places[0].size == pytest.approx(0.0002)


def _records(tmp_path, kind):
    import json
    out = []
    for f in sorted((tmp_path / "logs" / "dn-test").glob("dn-*.jsonl")):
        out += [r for r in map(json.loads, f.read_text(encoding="utf-8").splitlines()) if r.get("kind") == kind]
    return out


async def test_reviewc_a_maker_deleverage_of_one_minimum_order_is_journalled_done_without_a_trade(tmp_path, clock):
    """The whole guard: distance 0.97 T (a maker trim). The cut of exactly one minimum order is never sent, and
    _delever_guard's own "done" test (trim left < _trim_min_usd) reads the same float hair as done: delever_done is
    journalled, the position is untouched, and every recheck_s the guard trims again and is "done" again. Only a
    distance under urgent_frac x T (taker IOCs through _unwind) would cut it."""
    from dn_fixtures import make_cfg, step
    cfg = make_cfg(tmp_path, profile="default")
    cfg["markets"] = ["BTC"]
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.004, hedge_specs=LIGHTER_SPECS)
    txf.set("BTC", 60000.0, 60000.1)
    hlf.set("BTC", 60090.0, 60091.0)
    ctl._plan = lambda now: None
    u0 = 0.0007
    held_by_hand(ctl, tx_ex, hl_ex, clock, u0, -u0)
    ctl.plans["BTC"] = MarketPlan(1, u0 * 60000.0, u0, clock() - 1e6)
    t = ctl.threshold_pct("BTC")
    assert 0.6 * t < 2.9 < t, t
    hl_ex.liq_distance_pct = lambda s: 2.9 if s == "BTC" and hl_ex.pos_units(s) else None   # 0.97 T: maker trim
    await step(ctl, clock, txf, hlf, s=0.5, n=6)
    assert _records(tmp_path, "delever"), "the guard trims"
    assert ctl.plans["BTC"].units == pytest.approx(u0 - 0.0002)
    assert tx_ex.pos_units("BTC") == pytest.approx(u0)
    assert not _records(tmp_path, "delever_done"), \
        "delever_done was journalled while the cut of 0.0002 was never sent (the position is still 0.0007)"


async def test_reviewc_control_with_the_old_padded_minimum_the_same_deleverage_trades(tmp_path, clock, monkeypatch):
    """Control (passes): the same world with min_usd as it was before hedge-4 (min_base padded 5% in dollars). The
    cut is 0.0003, it rests as a reduce-only maker order, and no delever_done is journalled before it fills. So the
    failure above is the fix's, not the fixture's."""
    from dn_fixtures import make_cfg, step
    from lbot.strategies.delta_neutral import PairController

    def old_min_usd(self, leg, sym, mid=None):
        sp = leg.specs[sym]
        mid = mid or leg.mid(sym) or 0.0
        return max(float(self.d["hedge"]["min_usd"]), sp.min_quote, 1.05 * sp.min_base * mid)
    monkeypatch.setattr(PairController, "min_usd", old_min_usd)
    cfg = make_cfg(tmp_path, profile="default")
    cfg["markets"] = ["BTC"]
    ctl, txf, hlf, tx_ex, hl_ex = build_pair(tmp_path, clock, cfg, carry=0.004, hedge_specs=LIGHTER_SPECS)
    txf.set("BTC", 60000.0, 60000.1)
    hlf.set("BTC", 60090.0, 60091.0)
    ctl._plan = lambda now: None
    u0 = 0.0007
    held_by_hand(ctl, tx_ex, hl_ex, clock, u0, -u0)
    ctl.plans["BTC"] = MarketPlan(1, u0 * 60000.0, u0, clock() - 1e6)
    hl_ex.liq_distance_pct = lambda s: 2.9 if s == "BTC" and hl_ex.pos_units(s) else None
    await step(ctl, clock, txf, hlf, s=0.5, n=6)
    assert _records(tmp_path, "delever")
    o = tx_ex.order(ctl.work["BTC"]) if ctl.work["BTC"] is not None else None
    assert o is not None and o.is_ask and o.reduce_only and o.size == pytest.approx(0.0003)
    assert not _records(tmp_path, "delever_done")
