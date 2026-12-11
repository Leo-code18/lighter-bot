"""12 Dec audit 3: the neighbours of the super-1, super-2, super-4 and console-1, -4, -5, -6 fixes, i.e. what the fixes
must not change. Paper exchanges, fake clocks and tmp_path only: nothing is started, nothing goes on the network."""
import asyncio
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_bot                                                   # noqa: E402
import run_dn                                                    # noqa: E402
from dn_fixtures import Clock, build_pair, make_cfg, step        # noqa: E402
from lbot import awake, dn as dn_cli, singleton                  # noqa: E402
from lbot.dn_app import DnApp, handle, paper_resume_check        # noqa: E402
from lbot.envs import EnvError                                   # noqa: E402
from lbot.strategies import dn_config as dncfg                   # noqa: E402
from test_console_cmds import gap_cfg, hold, pin, HOUR0          # noqa: E402
from test_super_edges import harness, resume_cfg, saved_run      # noqa: E402


# ------------------------------------------------------------------------------------------------ super-1

class SilentFeed:
    def __init__(self):
        self.stopped = False

    async def run(self):
        await asyncio.sleep(3600)

    async def wait_ready(self, timeout):
        return False

    def stop(self):
        self.stopped = True


def test_super1_books_late_exit_1_after_a_clean_shutdown(tmp_path, monkeypatch, capsys):
    """Books late: exit 1 (every supervisor retries it), the feeds stopped, the keep-awake released, the journal
    closed, and a line that says it will be retried. The engine never started."""
    cfg = resume_cfg(tmp_path)
    feeds, seen = [], {}

    async def build(self):
        self.tx_feed, self.hl_feed = SilentFeed(), SilentFeed()
        feeds.extend([self.tx_feed, self.hl_feed])
        seen["app"] = self

    import lbot.app
    monkeypatch.setattr(lbot.app, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(DnApp, "build", build)
    monkeypatch.setattr(awake, "hold", lambda: seen.setdefault("held", True))
    monkeypatch.setattr(awake, "release", lambda: seen.setdefault("released", True))
    code = dn_cli.main(["--config", cfg["_path"], "run", "--mode", "paper", "--hours", "1"])
    assert code == 1
    assert "supervisor will retry" in capsys.readouterr().err
    assert all(f.stopped for f in feeds) and seen.get("released")
    app = seen["app"]
    assert all(t.done() for t in app.tasks)                      # the feed tasks were cancelled, nothing else ran
    assert not [t for t in app.tasks if t.get_name().startswith("engine")]


def test_super1_a_config_problem_still_exits_2_and_the_supervisor_stops(tmp_path, monkeypatch, capsys):
    cfg = resume_cfg(tmp_path)

    async def build(self):
        raise EnvError("dn.leverage.hedge leaves 1.0% to liquidation")

    import lbot.app
    monkeypatch.setattr(lbot.app, "setup_logging", lambda *a, **k: None)
    monkeypatch.setattr(DnApp, "build", build)
    codes = []

    def bot(args, n, ft):
        codes.append(dn_cli.main(["--config", cfg["_path"], "run", "--mode", "paper", "--hours", "1"]))
        return codes[-1]

    starts, _ = harness(monkeypatch, tmp_path, cfg, ["--mode", "paper", "--hours", "168", "--config", cfg["_path"]],
                        bot)
    assert codes == [2] and len(starts) == 1
    assert "refusing to start" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ super-2

def test_super2_fresh_stops_once_a_start_has_opened_the_fresh_run(tmp_path, monkeypatch):
    """The fresh run opened (a state file whose run started after the supervisor did), then a crash: the restart
    must CONTINUE that run, without --fresh."""
    cfg = resume_cfg(tmp_path)
    t0 = 1_800_000_000.0
    state = saved_run(tmp_path, cfg, t0 - 48 * 3600.0, t0 + 120 * 3600.0)
    sup_state = Path(cfg["_root"]) / "state" / f"{dncfg.channel('paper', cfg)}-{cfg['env']}-paper.json"

    def bot(args, n, ft):
        if n == 1:
            assert paper_resume_check(state, cfg, ft.time(), "--fresh" in args) is not None
            d = json.loads(state.read_text(encoding="utf-8"))
            d["run"] = {"started": ft.time() + 5.0, "deadline": ft.time() + 168 * 3600.0, "hours": 168.0}
            sup_state.parent.mkdir(parents=True, exist_ok=True)
            sup_state.write_text(json.dumps(d), encoding="utf-8")     # the bot opened its fresh run here
            ft.t += 3600.0
            return 1                                                # ... and crashed an hour later
        return 0

    starts, _ = harness(monkeypatch, tmp_path, cfg, ["--mode", "paper", "--hours", "168", "--fresh",
                                                      "--config", cfg["_path"]], bot)
    assert "--fresh" in starts[0] and "--fresh" not in starts[1]


def test_super2_no_fresh_flag_no_fresh_on_any_start(tmp_path, monkeypatch):
    cfg = resume_cfg(tmp_path)
    starts, _ = harness(monkeypatch, tmp_path, cfg, ["--mode", "paper", "--hours", "168", "--config", cfg["_path"]],
                        lambda args, n, ft: 1 if n < 3 else 0)
    assert len(starts) == 3 and not any("--fresh" in s for s in starts)


def test_super2_fresh_taken_reads_the_saved_run(tmp_path):
    p = tmp_path / "s.json"
    assert run_dn.fresh_taken(None, 100.0)                      # no paper.resume: first start only, as before
    assert not run_dn.fresh_taken(p, 100.0)                     # no saved run yet
    p.write_text("not json", encoding="utf-8")
    assert not run_dn.fresh_taken(p, 100.0)
    p.write_text(json.dumps({"run": {"started": 99.0}}), encoding="utf-8")
    assert not run_dn.fresh_taken(p, 100.0)
    p.write_text(json.dumps({"run": {"started": 101.0}}), encoding="utf-8")
    assert run_dn.fresh_taken(p, 100.0)
    p.write_text(json.dumps({"plans": {}}), encoding="utf-8")   # a state file without a run (paper.resume off)
    assert not run_dn.fresh_taken(p, 100.0)


def _app_with_saved_run(tmp_path, monkeypatch, fresh):
    cfg = resume_cfg(tmp_path)
    t0 = 1_800_000_000.0
    src = saved_run(tmp_path, cfg, t0 - 48 * 3600.0, t0 + 120 * 3600.0)
    app = DnApp(cfg, "paper", False)
    app.fresh = fresh
    state = app.root / "state" / f"{app.channel}-{cfg['env']}-paper.json"
    if src != state:
        state.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, state)

    async def no_network(self, *a, **k):
        raise OSError("network down while loading the market specs")

    monkeypatch.setattr(dncfg, "primary_venue", lambda c: "lighter")
    monkeypatch.setattr(DnApp, "_lighter_specs", no_network)
    import lbot.dn_app as dn_app_mod
    monkeypatch.setattr(dn_app_mod.time, "time", lambda: t0)
    return app, state


def test_super2_build_decides_fresh_before_the_network(tmp_path, monkeypatch):
    app, state = _app_with_saved_run(tmp_path, monkeypatch, fresh=True)
    monkeypatch.setattr(singleton, "acquire", lambda *a, **k: True)
    with pytest.raises(OSError):
        asyncio.run(app.build())
    assert not state.exists() and state.with_name(state.name + ".prev").exists()
    assert app.fresh_why is not None


def test_super2_build_without_fresh_keeps_the_saved_run(tmp_path, monkeypatch):
    app, state = _app_with_saved_run(tmp_path, monkeypatch, fresh=False)
    monkeypatch.setattr(singleton, "acquire", lambda *a, **k: True)
    with pytest.raises(OSError):
        asyncio.run(app.build())
    assert state.exists() and not state.with_name(state.name + ".prev").exists()


def test_super2_a_second_copy_never_sets_the_running_bots_files_aside(tmp_path, monkeypatch):
    app, state = _app_with_saved_run(tmp_path, monkeypatch, fresh=True)
    monkeypatch.setattr(singleton, "acquire", lambda *a, **k: False)      # the mutex is held by the running bot
    with pytest.raises(EnvError, match="already running"):
        asyncio.run(app.build())
    assert state.exists() and not state.with_name(state.name + ".prev").exists()


# ------------------------------------------------------------------------------------------------ super-4

def test_super4_hours_args_never_prints_zero_and_is_otherwise_unchanged():
    t0 = 1_800_000_000.0
    d = t0 + 168 * 3600.0
    assert run_bot.hours_args(168.0, d, False, d - 0.1) == ["--hours", "0.0001"]
    assert run_bot.hours_args(168.0, d, False, d - 0.5 * 3600.0) == ["--hours", "0.5000"]
    assert run_bot.hours_args(168.0, d, False, d) is None and run_bot.hours_args(168.0, d, False, d + 1) is None
    assert run_bot.hours_args(168.0, d, True, d - 0.1) == ["--hours", "168.0"]


@pytest.mark.parametrize("hours, end", [(None, None), (0.0, 0.0), (2.0, 2.0)])
def test_super4_paper_run_deadline_none_only_without_hours(tmp_path, hours, end):
    cfg = resume_cfg(tmp_path)
    now = 1_800_000_000.0
    ctl, *_ = build_pair(tmp_path, Clock(now), cfg)
    app = DnApp.__new__(DnApp)
    app.ctl, app.hours, app.fresh_why = ctl, hours, "no saved run"
    rec = app._paper_run(now)
    assert rec["run_deadline"] == (None if end is None else now + end * 3600.0)


# ------------------------------------------------------------------------------------------------ console-1

def _carried_halt(ctl, clock):
    eq = ctl.trusted_equity()
    limit = float(ctl.pair_risk.p["daily_loss_usd"])
    now = clock()
    ctl._loss_carry = (now - float(ctl.d["loss_confirm_s"]) - 1.0, eq + limit + 5.0, now + 60.0)
    ctl._carried_loss(now, eq)


async def test_console1_carried_halt_flatten_survives_kill_and_a_restart(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    _carried_halt(ctl, clock)
    assert ctl.loss_flatten
    await handle(SimpleNamespace(ctl=ctl), "kill")
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert again.loss_flatten and again.flattening and again.pair_risk.paused == "killed from console"
    assert "flatten is already under way" in await handle(SimpleNamespace(ctl=again), "exit")
    assert again.resume() == "resumed"
    assert not again.loss_flatten and not again.exit_all and again.pair_risk.paused is None
    third, *_ = build_pair(tmp_path, clock, cfg)
    assert not third.loss_flatten and not third.flattening


async def test_console1_an_old_state_file_without_the_flag_loads_false(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, *_ = build_pair(tmp_path, clock, cfg)
    ctl.pair_risk.paused, ctl.pair_risk.flatten = "flatten from console", True
    ctl.save_state()
    d = json.loads(ctl.state_path.read_text(encoding="utf-8"))
    del d["loss_flatten"]
    ctl.state_path.write_text(json.dumps(d), encoding="utf-8")
    again, *_ = build_pair(tmp_path, clock, cfg)
    assert not again.loss_flatten and not again.load_error
    assert again.flattening and again.pair_risk.flatten          # the console flatten itself is restored as before


async def test_console1_kill_still_stops_a_console_flatten(tmp_path):
    """`kill` overriding a console `flatten` is intended and unchanged."""
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    app = SimpleNamespace(ctl=ctl)
    await handle(app, "flatten")
    await handle(app, "kill")
    await step(ctl, clock, txf, hlf, n=20)
    assert not ctl.loss_flatten and not ctl.flattening
    assert tx.pos_units("BTC") == pytest.approx(0.01) and hl.pos_units("BTC") == pytest.approx(-0.01)


# ------------------------------------------------------------------------------------------------ console-4

async def _partly_filled(tmp_path):
    from dn_fixtures import sell_through
    from test_dn_pair_step import COARSE, one_market
    clock = Clock()
    cfg = one_market(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg, hedge_specs=COARSE)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf, n=2)
    o = [o for o in tx.orders.values() if o.status == "open"]
    sell_through(txf, "BTC", o[0].price - 1.0, size=0.0013)
    await step(ctl, clock, txf, hlf, n=2)
    assert tx.pos_units("BTC") == pytest.approx(0.0013) and hl.pos_units("BTC") == pytest.approx(-0.001)
    return clock, cfg, ctl, txf, hlf, tx, hl


async def test_console4_the_trim_stops_at_the_floor_the_hedge_matches(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await _partly_filled(tmp_path)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=240)
    assert tx.pos_units("BTC") == pytest.approx(0.001) and hl.pos_units("BTC") == pytest.approx(-0.001)
    assert ctl.pair_risk.paused == "killed from console"


async def test_console4_stop_sends_nothing_but_cancels(tmp_path):
    clock, cfg, ctl, txf, hlf, tx, hl = await _partly_filled(tmp_path)
    (Path(cfg["_root"]) / "STOP").write_text("")
    await step(ctl, clock, txf, hlf, n=60)
    assert tx.pos_units("BTC") == pytest.approx(0.0013) and hl.pos_units("BTC") == pytest.approx(-0.001)
    assert not [o for o in tx.orders.values() if o.status == "open"]


async def test_console4_kill_on_a_hedged_position_on_the_grid_sends_nothing(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    n0 = len(tx.orders)
    await handle(SimpleNamespace(ctl=ctl), "kill")
    await step(ctl, clock, txf, hlf, n=40)
    assert len(tx.orders) == n0
    assert tx.pos_units("BTC") == pytest.approx(0.01) and hl.pos_units("BTC") == pytest.approx(-0.01)


# ------------------------------------------------------------------------------------------------ console-5

async def test_console5_exit_unpaused_unchanged_and_paused_stays_paused(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path)
    ctl, txf, hlf, tx, hl = build_pair(tmp_path, clock, cfg)
    hold(tx, hl, "BTC", 0.01)
    pin(ctl, 0.01)
    await step(ctl, clock, txf, hlf)
    app = SimpleNamespace(ctl=ctl)
    assert (await handle(app, "exit")).startswith("exit: maker orders take every market to flat")
    assert ctl.exit_all
    await handle(app, "resume")
    await handle(app, "kill")
    out = await handle(app, "exit")
    assert "NOTHING exits yet" in out and "killed from console" in out
    await step(ctl, clock, txf, hlf, n=20)
    assert ctl.pair_risk.paused == "killed from console"        # the reply does not lift the pause
    assert tx.pos_units("BTC") == pytest.approx(0.01)
    assert not [o for o in tx.orders.values() if o.status == "open"]


# ------------------------------------------------------------------------------------------------ console-6

async def test_console6_unlisted_market_refused_under_the_hourly_rule(tmp_path):
    clock = Clock(float(HOUR0) + 60.0)
    cfg = gap_cfg(tmp_path, {"BTC": 1})
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    app = SimpleNamespace(ctl=ctl)
    for line in ("boost ETH long", "boost ETH auto"):
        out = await handle(app, line)
        assert "dn.boost.directions" in out and "add ETH" in out, out
    assert "ETH" not in ctl.planner.boost and "ETH" not in ctl.boost_manual
    out = await handle(app, "boost BTC short")                   # a listed market: accepted as before
    assert "leaves it alone" in out and ctl.planner.boost["BTC"] == -1 and "BTC" in ctl.boost_manual


async def test_console6_fixed_direction_mode_unchanged(tmp_path):
    clock = Clock()
    cfg = make_cfg(tmp_path, boost={"directions": {"BTC": 1}}, alloc={"mode": "equal", "max_weight": 1.0})
    ctl, *_ = build_pair(tmp_path, clock, cfg, carry=0.0)
    if ctl.gap_auto is not None:
        pytest.skip("this fixture runs the hourly rule")
    out = await handle(SimpleNamespace(ctl=ctl), "boost ETH long")
    assert "until a restart" in out and ctl.planner.boost.get("ETH") == 1
