"""cstate-3 (13 Dec audit b): the keys added to the state file tonight are meant to cost only themselves when they cannot
be read ("Anything unreadable here costs the minutes only, never the state file"; _restore_loss, _restore_closed and
_restore_funding the same). Two do not:
- "trimmed_at" is read with a bare float(v) inside _load_state's main try: one null (or non-numeric) value makes the
  whole file "unreadable": testnet/live start PAUSED, a paper.resume run is set aside and starts again from the
  opening balances (dn_app's load_error path).
- "moves" catches TypeError and ValueError only. A minute saved as Infinity (Python's json writes and reads it) makes
  int() raise OverflowError, which neither that handler nor _load_state's (OSError, ValueError, KeyError, TypeError,
  IndexError) catches: PairController() raises and the bot cannot start at all.
The current writer never produces these values (trimmed_at holds clock floats, minutes are ints): a hand-edited file
or a later version writing null for a cleared entry. Paper exchanges and a fake clock only."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402


def _saved(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    for i in range(5):
        ctl.moves.observe("BTC", 80000.0 + i)
        clock.advance(60)
    ctl.plans["BTC"].dir = 1                          # something worth keeping in the saved run
    ctl.save_state()
    path = Path(cfg["_root"]) / "state" / "dn.json"
    return clock, cfg, path, json.loads(path.read_text(encoding="utf-8"))


def test_a_null_trimmed_at_entry_costs_that_entry_only(tmp_path):
    clock, cfg, path, d = _saved(tmp_path)
    d["trimmed_at"] = {"BTC": None}
    path.write_text(json.dumps(d), encoding="utf-8")
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert not again.load_error and again.pair_risk.paused is None, again.pair_risk.paused
    assert again.plans["BTC"].dir == 1


def test_an_infinite_minute_in_moves_costs_the_minutes_only(tmp_path):
    clock, cfg, path, d = _saved(tmp_path)
    d["moves"]["BTC"][0][0] = float("inf")
    path.write_text(json.dumps(d), encoding="utf-8")   # json writes Infinity
    again, *_ = build_pair(tmp_path, clock, cfg)       # raises OverflowError today: the bot cannot start
    assert not again.load_error and again.plans["BTC"].dir == 1
