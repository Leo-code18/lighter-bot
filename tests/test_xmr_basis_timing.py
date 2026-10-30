"""tools/xmr_basis_timing.py: the bot's basis_k rule replayed on a series (EMA tau 1 h, at most 60 min of waiting)."""
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import xmr_basis_timing as bt  # noqa: E402


def noisy(n_s: int, seed: int = 1, step: int = 30):
    rng = random.Random(seed)
    return [(float(t), 5.0 + rng.gauss(0.0, 1.0)) for t in range(0, n_s, step)]


def test_a_basis_drifting_against_the_order_waits_the_full_hour_and_pays_the_drift():
    """Like the bot's check (dev <= -k sd for the order's side), a flat basis (sd 0) fills at once; one that keeps
    moving against a dYdX sell never turns favourable, so the order goes after 60 min at the worse level."""
    assert bt.simulate([(float(t), 5.0) for t in range(0, 4 * 3600, 30)], 3 * 3600.0, +1, 1.0) == (0.0, 0.0)
    s = [(float(t), -t / 600.0) for t in range(0, 5 * 3600, 30)]   # -6 bps an hour
    g, w = bt.simulate(s, 3 * 3600.0, +1, 1.0)
    assert w == pytest.approx(3600.0) and g == pytest.approx(-6.0)


def test_an_entry_sells_dydx_on_the_first_spike_up_and_an_exit_buys_on_a_dip():
    s = noisy(4 * 3600)
    t0 = 3 * 3600.0
    up = [(t, b + (20.0 if t == t0 + 600 else 0.0)) for t, b in s]
    g, w = bt.simulate(up, t0, +1, 1.0)                      # selling dYdX: a rich dYdX is the fill
    assert w <= 600 and g > 0
    down = [(t, b - (20.0 if t == t0 + 600 else 0.0)) for t, b in s]
    g2, w2 = bt.simulate(down, t0, -1, 1.0)                  # buying it back: a cheap dYdX is the fill
    assert w2 <= 600 and g2 > 0
    i0, i1 = bt.fill_index(up, t0, +1, 1.0)
    assert up[i0][0] == t0 and up[i1][0] - t0 == pytest.approx(w)


def test_an_immediately_favourable_basis_fills_at_once():
    s = noisy(4 * 3600)
    t0 = 3 * 3600.0
    s = [(t, b + (30.0 if t == t0 else 0.0)) for t, b in s]
    assert bt.simulate(s, t0, +1, 1.0) == (0.0, 0.0)


def test_a_pulled_dydx_ask_lifts_the_mid_but_not_the_price_an_entry_sells_at(tmp_path):
    """The touch replay's point (30 Oct capture): the rule fires on the mid basis, and when dYdX's ask is pulled the mid
    jumps while the bid an entry sells into stays put, so the gain at the mid is not a gain at executable prices."""
    p = tmp_path / "touch.csv"
    lines = ["t,d_bid,d_ask,l_bid,l_ask,d_sell,d_buy,l_sell,l_buy"]
    for t in range(3 * 3600):
        ask = 100.50 if t % 600 < 5 else 100.02                 # the ask pulled for 5 s every 10 min (book 50 bps wide)
        lines.append(f"{t},100.00,{ask:.2f},100.00,100.01,100.00,{ask:.2f},100.00,100.01")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = bt.touch_replay(p, [1.0])
    entry = next(x for x in out if x.startswith("| entry")).split("|")
    assert int(entry[3]) == 60 and float(entry[4]) > 10                        # the mid says +20-odd bps
    assert float(entry[5]) == 0.0 and entry[8].strip().startswith("+0.00")    # executable, guarded or not: nothing
