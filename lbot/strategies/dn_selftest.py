"""Testnet-only selftest of the pair's two order adapters, through the real gate. Refuses any real-money env.

    python -m lbot.dn --config config.dn.yaml selftest      (config: mode testnet, env txflow_testnet,
                                                             dn.hedge_env hl_testnet; test keys in .env)

Steps, each PASS / FAIL / SKIP:
  1  gate + keys      testnet pairing, .env envs match, keys load (never printed)
  2  hl start         adapter starts: account state read, orphans cancelled, leverage set, equity > 0
  3  hl hedge open    minimum IOC buy (about $12) approved by LegRisk as a hedge of a pretend TxFlow short,
                      filled, counted once (response + WebSocket)
  4  hl hedge close   reduce-only IOC sell of the same size: flat again
  5  tx post-only     (needs lbot/txflow_exchange.py) ALO buy 2% under the bid rests, then cancel removes it
  6  secrets          neither agent key appears in the log file
About $0.01 of test fees; nothing touches a real-money venue.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from .. import config as core
from ..envs import EnvError, get_env
from ..hyperliquid import HlFeed, HlRest, get_hl_env, load_specs_hl, round_px
from ..orders import Place, Veto
from .delta_neutral import HEDGE
from .dn_config import check_pair_gate, leg_risk_params
from .dn_risk import LegRisk

log = logging.getLogger("lbot.dn.selftest")


class _PretendPair:
    """The pair view for step 3/4: the TxFlow leg is 'short' `units`, so a hedge buy of that size shrinks it."""

    def __init__(self, ex, sym: str, units: float):
        self.ex, self.sym, self.units = ex, sym, units

    def net_units(self, sym):
        return -self.units + self.ex.pos_units(sym) if sym == self.sym else 0.0

    def entry_blockers(self, sym, units):
        return ["selftest"]

    def exit_blockers(self, sym):
        return ["selftest"]

    def hedge_room_ok(self, sym, add_usd):
        return None


async def run_selftest(cfg: dict) -> int:
    rows: list[tuple[str, str, str]] = []

    def row(step, ok, detail=""):
        rows.append((step, "PASS" if ok is True else ("SKIP" if ok is None else "FAIL"), detail))
        print(f"{step:<18} {rows[-1][1]:<5} {core.scrub(str(detail))}", flush=True)

    tx_env, hl_env = get_env(cfg["env"]), get_hl_env(cfg["dn"]["hedge_env"])
    if tx_env.real_money or hl_env.real_money:
        print("selftest refuses real-money venues: set env txflow_testnet and dn.hedge_env hl_testnet")
        return 2
    root = Path(cfg["_root"])
    try:
        check_pair_gate(cfg, "testnet", False)
        tx_creds = core.load_txflow_creds(root)
        from ..hyperliquid_exchange import HlExchange, load_hl_creds
        hl_creds = load_hl_creds(root)
        if tx_creds.env != tx_env.name or hl_creds.env != hl_env.name:
            raise EnvError(f".env envs {tx_creds.env}/{hl_creds.env} do not match the config {tx_env.name}/{hl_env.name}")
        hl_creds.register_secret()
        core.install_secret_filter(tx_creds)
        row("1 gate + keys", True, f"txflow {tx_creds.account} / hyperliquid {hl_creds.account}")
    except (EnvError, core.ConfigError) as e:
        row("1 gate + keys", False, e)
        return 1
    sym = "BTC"
    async with HlRest(hl_env.rest) as r:
        specs = await load_specs_hl(r, [sym])
    feed = HlFeed(hl_env, specs)
    ftask = asyncio.create_task(feed.run())
    ex = None
    try:
        if not await feed.wait_ready(30):
            row("2 hl start", False, "no Hyperliquid testnet book in 30 s")
            return 1
        ex = HlExchange(env=hl_env, creds=hl_creds, specs=specs, feed=feed, cfg=cfg, mode="testnet", live_ok=False)
        risk = LegRisk(leg_risk_params(cfg), cfg["capital_usd"], specs, root, leg=HEDGE, dn=cfg["dn"])

        class View:
            now = staticmethod(time.time)
            fair = mark = staticmethod(lambda s: feed.books[s].mid)
            pos_units = staticmethod(lambda s: ex.pos_units(s))
            live_orders = staticmethod(lambda s=None: ex.live_orders(s))
            equity = staticmethod(lambda: ex.equity())
            liq_distance_pct = staticmethod(lambda s: ex.liq_distance_pct(s))
            guard_reasons = staticmethod(lambda s: [])
            order = staticmethod(lambda c: ex.order(c))

        risk.view = View()
        ex.approver, ex.halt_check = risk.approve, risk.halted
        await ex.start()
        eq = ex.equity()
        row("2 hl start", bool(eq and eq > 0), f"equity {eq}, position {ex.pos_units(sym)}")
        if not eq or ex.pos_units(sym):
            row("3 hl hedge open", None, "needs testnet USDC and a flat BTC position")
            return 1
        sp = specs[sym]
        bk = feed.books[sym]
        units = sp.floor_sz(12.0 / bk.mid) + sp.step
        risk.pair = _PretendPair(ex, sym, units)
        px = round_px(bk.best_ask * 1.0008, sp.size_dec, up=True)
        fills = []
        ex.on_fill = fills.append
        try:
            rep = await ex.submit([risk.approve(Place(sym, False, px, units, int(time.time() * 1000) * 100,
                                                      tif="ioc", tag="hedge"))])
            ok = rep.results[0].ok and abs(ex.pos_units(sym) - units) < sp.step / 2
            for _ in range(50):
                if fills:
                    break
                await asyncio.sleep(0.2)
            row("3 hl hedge open", ok and bool(fills), f"{rep.results[0].detail}; pos {ex.pos_units(sym)}; "
                f"stream fills {len(fills)} fee {sum(f.fee_usd for f in fills):.4f}")
        except Veto as v:
            row("3 hl hedge open", False, f"gate veto {v.reason}")
        if ex.pos_units(sym):
            risk.pair = _PretendPair(ex, sym, 0.0)
            px = round_px(bk.best_bid * 0.9992, sp.size_dec, up=False)
            rep = await ex.submit([risk.approve(Place(sym, True, px, abs(ex.pos_units(sym)),
                                                      int(time.time() * 1000) * 100 + 1, tif="ioc",
                                                      reduce_only=True, tag="hedge"))])
            await asyncio.sleep(2)
            row("4 hl hedge close", rep.results[0].ok and abs(ex.pos_units(sym)) < sp.step / 2,
                f"{rep.results[0].detail}; pos {ex.pos_units(sym)}")
        await _txflow_step(cfg, tx_creds, row)
    finally:
        if ex is not None:
            await ex.stop()
        feed.stop()
        ftask.cancel()
    logtxt = ""
    for f in (root / "logs").glob("bot-dn-testnet*.log"):
        logtxt += f.read_text(encoding="utf-8", errors="replace")
    leaked = core.scrub(logtxt) != logtxt              # scrub() only changes text that holds a registered key
    row("6 secrets", not leaked, "no agent key in logs" if not leaked else "KEY FOUND IN A LOG")
    print("\n| Step | Result | Detail |\n|---|---|---|")
    for s, r, d in rows:
        print(f"| {s} | {r} | {core.scrub(str(d))} |")
    return 0 if all(r != "FAIL" for _, r, _ in rows) else 1


async def _txflow_step(cfg, tx_creds, row) -> None:
    """Filled in once lbot/txflow_exchange.py (market-maker build) lands; until then its own selftest covers it."""
    try:
        from .. import txflow_exchange  # noqa: F401  # type: ignore[attr-defined]
    except ImportError:
        row("5 tx post-only", None, "lbot/txflow_exchange.py not in this checkout yet")
        return
    row("5 tx post-only", None, "adapter present: run its own TxFlow selftest; pair step pending")
