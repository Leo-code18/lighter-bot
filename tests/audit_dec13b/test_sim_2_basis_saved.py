"""sim-2 (13 Dec audit 5): the rules of the saved basis average, beside the replay in test_sim_replay.py. It comes back
only when its last observation is at most entry.basis_warm_s old; never warmer than the process that wrote it; a file
written before the fix (no "basis") starts cold as before; anything unreadable costs the average only, never the state
file. Paper exchanges and a fake clock only."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dn_fixtures import Clock, build_pair, make_cfg                    # noqa: E402

WARM = 300.0


def _saved(tmp_path, seen_s):
    """A pair that has watched the basis for seen_s seconds, then saved its state."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    cfg["dn"]["entry"]["basis_warm_s"] = WARM
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    for i in range(int(seen_s // 10) + 1):
        ctl.basis.observe("BTC", 80000.0, 80090.0 + (i % 3))
        if i < int(seen_s // 10):
            clock.advance(10)
    ctl.plans["BTC"].dir = 1
    ctl.save_state()
    path = Path(cfg["_root"]) / "state" / "dn.json"
    return clock, cfg, ctl, path, json.loads(path.read_text(encoding="utf-8"))


def test_a_short_stop_keeps_the_average_and_its_warmth(tmp_path):
    clock, cfg, old, _, _ = _saved(tmp_path, 400)
    clock.advance(30)                                   # down 30 s
    new, *_ = build_pair(tmp_path, clock, cfg)
    assert not new.load_error and new.plans["BTC"].dir == 1
    assert new.basis.warm("BTC")
    assert new.basis.ema["BTC"] == old.basis.ema["BTC"] and new.basis.var["BTC"] == old.basis.var["BTC"]


def test_the_restored_average_is_never_warmer_than_its_writer(tmp_path):
    clock, cfg, _, _, _ = _saved(tmp_path, 100)         # the writer had watched 100 s of the 300 s warm-up
    clock.advance(250)                                  # down 250 s: not counted as watched
    new, *_ = build_pair(tmp_path, clock, cfg)
    assert "BTC" in new.basis.ema and not new.basis.warm("BTC")
    clock.advance(199)
    assert not new.basis.warm("BTC")
    clock.advance(1)
    assert new.basis.warm("BTC")


def test_a_long_stop_starts_cold_as_before(tmp_path):
    clock, cfg, _, _, _ = _saved(tmp_path, 400)
    clock.advance(WARM + 1)
    new, *_ = build_pair(tmp_path, clock, cfg)
    assert not new.load_error and "BTC" not in new.basis.ema and not new.basis.warm("BTC")


def test_a_file_without_the_key_starts_cold_as_before(tmp_path):
    clock, cfg, _, path, d = _saved(tmp_path, 400)
    del d["basis"]                                      # written by c9979b1
    path.write_text(json.dumps(d), encoding="utf-8")
    new, *_ = build_pair(tmp_path, clock, cfg)
    assert not new.load_error and new.plans["BTC"].dir == 1 and not new.basis.ema


def test_an_unreadable_average_costs_the_average_only(tmp_path):
    clock, cfg, _, path, d = _saved(tmp_path, 400)
    for bad in ({"BTC": {**d["basis"]["BTC"], "ema": None}}, {"BTC": {**d["basis"]["BTC"], "t": float("inf")}},
                {"BTC": {**d["basis"]["BTC"], "var": -1.0}}, {"BTC": [1, 2]}, {"BTC": "x"}, ["x"]):
        d["basis"] = bad
        path.write_text(json.dumps(d), encoding="utf-8")
        new, *_ = build_pair(tmp_path, clock, cfg)
        assert not new.load_error and new.pair_risk.paused is None and new.plans["BTC"].dir == 1
        assert not new.basis.ema and not new.basis.warm("BTC"), bad
