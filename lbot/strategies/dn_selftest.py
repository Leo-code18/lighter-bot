"""Testnet-only selftest of the pair's two order adapters, through the real gate. Refuses any real-money env.

    python -m lbot.dn --config config.dn.yaml selftest      (config: mode testnet, env txflow_testnet,
                                                             dn.hedge_env rh_testnet (or hl_testnet); test keys
                                                             in .env)

Steps, each PASS / FAIL / SKIP:
  1  gate + keys      testnet pairing, .env envs match, keys load (never printed); no wallet key in .env
  2  hedge start      adapter starts: account read, orphans cancelled, leverage set, equity > 0 (Lighter: the
                      account's L1 wallet is dn.hedge_l1_address)
  3  hedge open       minimum IOC buy (about $12) approved by LegRisk as a hedge of a pretend TxFlow short,
                      filled, counted once
  4  hedge close      reduce-only IOC sell of the same size: flat again
  5  tx post-only     (needs lbot/txflow_exchange.py) ALO buy 2% under the bid rests, then cancel removes it
  6  secrets          no trading key appears in the log file
Lighter testnet charges nothing; Hyperliquid testnet about $0.01. Nothing touches a real-money venue.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

from .. import config as core
from ..envs import EnvError, get_env
from ..hyperliquid import HlFeed, HlRest, get_hl_env, load_specs_hl
from ..marketdata import LighterFeed, Rest, load_specs
from ..orders import Place, Veto
from ..ratelimit import SlidingWindow
from .delta_neutral import HEDGE, Leg
from .dn_config import check_pair_gate, hedge_real_money, hedge_venue, leg_cfg, leg_risk_params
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

    tx_env, h_name, venue = get_env(cfg["env"]), cfg["dn"]["hedge_env"], hedge_venue(cfg)
    if tx_env.real_money or hedge_real_money(h_name):
        print("selftest refuses real-money venues: set env txflow_testnet and dn.hedge_env rh_testnet (or hl_testnet)")
        return 2
    root = Path(cfg["_root"])
    try:
        from ..dn_app import check_no_wallet_key
        check_pair_gate(cfg, "testnet", False)
        check_no_wallet_key(root)
        tx_creds = core.load_txflow_creds(root)
        if venue == "lighter":
            h_creds = core.load_creds(root)
            who = f"lighter account {h_creds.account_index} key {h_creds.api_key_index}"
            core.install_secret_filter(h_creds)
        else:
            from ..hyperliquid_exchange import load_hl_creds
            h_creds = load_hl_creds(root)
            who = f"hyperliquid {h_creds.account}"
            h_creds.register_secret()
        if tx_creds.env != tx_env.name or h_creds.env != h_name:
            raise EnvError(f".env envs {tx_creds.env}/{h_creds.env} do not match the config {tx_env.name}/{h_name}")
        core.install_secret_filter(tx_creds)
        row("1 gate + keys", True, f"txflow {tx_creds.account} / {who}")
    except (EnvError, core.ConfigError) as e:
        row("1 gate + keys", False, e)
        return 1
    sym = "BTC"
    rest = env = limiter = None
    if venue == "lighter":
        env = get_env(h_name)
        limiter = SlidingWindow(int(cfg["dn"]["hedge_limits"]["requests_per_min"]))
        rest = Rest(env.rest, limiter=limiter)
        await rest.__aenter__()
        specs = await load_specs(rest, env, [sym])
        feed = LighterFeed(env, specs, readonly=False)
    else:
        async with HlRest(get_hl_env(h_name).rest) as r:
            specs = await load_specs_hl(r, [sym])
        feed = HlFeed(get_hl_env(h_name), specs)
    ftask = asyncio.create_task(feed.run())
    ex = None
    try:
        if not await feed.wait_ready(30):
            row("2 hedge start", False, f"no {venue} testnet book in 30 s")
            return 1
        lcfg = leg_cfg(cfg, HEDGE)
        if venue == "lighter":
            from ..lighter_exchange import LighterExchange
            ex = LighterExchange(env=env, creds=h_creds, specs=specs, feed=feed, rest=rest, limiter=limiter,
                                 cfg=lcfg, mode="testnet", live_ok=False)
        else:
            from ..hyperliquid_exchange import HlExchange
            ex = HlExchange(env=get_hl_env(h_name), creds=h_creds, specs=specs, feed=feed, cfg=lcfg, mode="testnet",
                            live_ok=False)
        risk = LegRisk(leg_risk_params(cfg, HEDGE), cfg["dn"]["hedge_capital_usd"], specs, root, leg=HEDGE,
                       dn=cfg["dn"])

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
        ex.approver, ex.halt_check = risk.approve, risk.stop_halt
        await ex.start()
        eq = ex.equity()
        l1_ok, l1_note = True, ""
        if venue == "lighter":
            d = await rest.get("/api/v1/account", {"by": "index", "value": str(h_creds.account_index)})
            l1 = str(((d.get("accounts") or [{}])[0]).get("l1_address") or "").lower()
            l1_ok = bool(l1) and l1 == str(cfg["dn"].get("hedge_l1_address") or "").strip().lower()
            l1_note = f"; L1 wallet {'matches' if l1_ok else 'is NOT'} dn.hedge_l1_address"
        row("2 hedge start", bool(eq and eq > 0) and l1_ok, f"equity {eq}, position {ex.pos_units(sym)}{l1_note}")
        if not eq or ex.pos_units(sym):
            row("3 hedge open", None, "needs testnet collateral and a flat BTC position")
            return 1
        sp = specs[sym]
        bk = feed.books[sym]
        units = sp.floor_sz(12.0 / bk.mid) + sp.step
        risk.pair = _PretendPair(ex, sym, units)
        leg = Leg(HEDGE, ex, feed, specs, risk, venue=venue)
        px = leg.px(sym, bk.best_ask * 1.0008, up=True)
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
            row("3 hedge open", ok and bool(fills), f"{rep.results[0].detail}; pos {ex.pos_units(sym)}; "
                f"stream fills {len(fills)} fee {sum(f.fee_usd for f in fills):.4f}")
        except Veto as v:
            row("3 hedge open", False, f"gate veto {v.reason}")
        if ex.pos_units(sym):
            risk.pair = _PretendPair(ex, sym, 0.0)
            px = leg.px(sym, bk.best_bid * 0.9992, up=False)
            rep = await ex.submit([risk.approve(Place(sym, True, px, abs(ex.pos_units(sym)),
                                                      int(time.time() * 1000) * 100 + 1, tif="ioc",
                                                      reduce_only=True, tag="hedge"))])
            await asyncio.sleep(2)
            row("4 hedge close", rep.results[0].ok and abs(ex.pos_units(sym)) < sp.step / 2,
                f"{rep.results[0].detail}; pos {ex.pos_units(sym)}")
        await _txflow_step(cfg, tx_creds, row)
    finally:
        if ex is not None:
            await ex.stop()
        feed.stop()
        ftask.cancel()
        if rest is not None:
            await rest.close()
    logtxt = ""
    for f in (root / "logs").glob("bot-dn-testnet*.log"):
        logtxt += f.read_text(encoding="utf-8", errors="replace")
    leaked = core.scrub(logtxt) != logtxt              # scrub() only changes text that holds a registered key
    row("6 secrets", not leaked, "no trading key in logs" if not leaked else "KEY FOUND IN A LOG")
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
