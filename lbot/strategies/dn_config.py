"""Config for the delta-neutral pair (TxFlow leg + Hyperliquid hedge leg).

One YAML file (default config.dn.yaml, git-ignored) deep-merged over the core DEFAULTS and DN_DEFAULTS
below. The core sections keep their meaning PER LEG: `capital_usd` is the collateral on EACH venue and the
`risk` caps bind each venue separately; the pair limits (net delta, legging, daily loss on the combined
equity) live under `dn`.

Real money needs every key at once (check_pair_gate):
  config `live: true`  +  the --live flag  +  `txflow.bot_permission_confirmed: true` with a
  `txflow.permission_reference` (TxFlow Terms of Use 3.1(l): bots need written permission)  +
  env txflow (real) paired with hedge env hl (real). A test exchange is only ever paired with a test exchange.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

from .. import config as core
from ..envs import ENVS, EnvError, get_env
from ..hyperliquid import HL_ENVS, get_hl_env

DN_CONFIG = "config.dn.yaml"

# Turnover presets (docs/delta-neutral.md, cost-per-point table). Every preset holds positions for HOURS:
#   min_hold_h          a position (or a resize) is never reversed before this, except for risk
#   rebalance_every_h   scheduled re-weighting by carry (None: only flips that pay after costs)
TURNOVER = {
    "hold":   {"min_hold_h": 8.0, "rebalance_every_h": None},
    "daily":  {"min_hold_h": 4.0, "rebalance_every_h": 24.0},
    "active": {"min_hold_h": 2.0, "rebalance_every_h": 8.0},
}

DN_DEFAULTS: dict = {
    "mode": "paper",
    "env": "txflow",               # TxFlow exchange: txflow (real money) | txflow_testnet
    "live": False,
    "markets": ["BTC", "ETH", "SOL"],
    "capital_usd": 700.0,          # collateral on TxFlow: only the margin it needs (TxFlow is new); the core
                                   # caps below are checked against it. Hyperliquid's is dn.hedge_capital_usd
    "risk": {
        "leverage_cap": 2.0,       # gross notional / leg equity, each venue (config refuses > 3)
        "max_inventory_usd": 800.0,    # one market, one leg
        "max_gross_usd": 1400.0,       # all markets, one leg (<= leverage_cap x capital_usd)
        "max_order_usd": 500.0,        # one order (TxFlow slices and HL hedges)
        "daily_loss_usd": 40.0,        # PAIR: combined equity of both venues vs 00:00 UTC (2% of $2k)
        "flatten_on_loss_halt": True,
        "min_liq_distance_pct": 12.0,  # no new risk below this on either leg (dn.liq.entry_floor_pct)
        "max_dev_bps": 30.0,           # a post-only order further than this from the venue mid is refused
        "unwind": {"enabled": True, "trigger_frac": 0.9, "target_frac": 0.5, "max_slippage_bps": 15.0},
    },
    "limits": {
        "requests_per_min": 240,   # TxFlow /exchange allows 10/s per IP; the pair needs a few per minute
        "reserve": 40,
    },
    "dn": {
        "hedge_env": "hl",         # hl (real money) | hl_testnet
        "hedge_capital_usd": 1300.0,   # collateral on Hyperliquid (with capital_usd: $2,000 in all)
        "notional_usd": 1300.0,    # most |position| per leg, summed over markets (only markets whose carry pays)
        "budget": {"weekly_cost_usd": 10.0},   # net cost (fees + legging - funding) per epoch above this: hold-only
        "turnover": "daily",       # hold | daily | active (TURNOVER above)
        "alloc": {
            "mode": "carry",       # carry: weights follow the funding carry | equal | best (one market)
            "min_weight": 0.15,    # every configured market keeps at least this share (carry mode)
            "max_weight": 0.6,
            "rebalance_min_usd": 150.0,   # smaller target changes are not traded
        },
        "carry": {
            "tau_h": 2.0,          # EMA of the funding difference (TxFlow funding is hourly)
            "horizon_h": 72.0,     # enter only if the carry pays a full round trip within this holding time
            "exit_horizon_h": 24.0,   # leave when holding would cost more than one exit within this
            "entry_confirm_h": 1.0,   # the carry's sign must have held this long before an entry ...
            "flip_confirm_h": 2.0,    # ... and before an exit
        },
        "costs_bps": {             # one-way cost per $ of TxFlow volume (both legs), used by the planner
            "tx_maker": 1.5, "hl_maker": 1.5, "hl_taker": 4.5, "hl_slip": 0.5, "legging": 1.0,
            "hedge_taker_share": 0.3,   # planning guess: share of maker-first hedges that end as IOCs
        },
        "entry": {
            "slice_usd": 300.0,    # one resting TxFlow order at a time per market, at most this big
            "offset_ticks": -1,    # -1: one tick inside the spread when there is room; 0: join the touch;
                                   # k > 0: k ticks behind it. Tuned by loop 1 within [-1, 3] when tuning is on
            "reprice_ticks": 2,    # follow the touch when it moved this many ticks away
            "min_rest_s": 3.0,     # least time between two modifies of the resting order
            "basis_tau_s": 3600.0,    # EMA of TxFlow mid / Hyperliquid mid (a steady ~-11 bps on 25 Oct)
            "basis_band_bps": 4.0,    # trade only while the basis is within this of its EMA
            "basis_warm_s": 300.0,    # no trading before the EMA has seen this much data
        },
        "hedge": {
            "mode": "maker_first", # maker_first: rest at the Hyperliquid touch, IOC only when it must; taker: IOC
            "maker_wait_s": 15.0,  # a maker hedge unfilled this long (from the naked start) becomes an IOC ...
            "maker_max_adverse_bps": 4.0,   # ... or as soon as the price ran this far against the naked leg
            "maker_reprice_ticks": 1,      # follow the touch when it moved this many ticks
            "maker_min_rest_s": 1.0,
            "taker_cap_usd_day": 1500.0,   # IOC hedge notional per UTC day above this: hold-only until tomorrow
            "min_usd": 11.0,       # Hyperliquid refuses orders under $10
            "slip_bps": 8.0,       # IOC limit this far through the Hyperliquid touch
            "retry_s": 1.0,
            "leverage_cap": 2.5,   # a hedge may take the hedge leg to this (entries stop at risk.leverage_cap)
            "max_spread_bps": 6.0, # no TxFlow entries/exits while the hedge market is wider than this
            "stale_s": 15.0,       # a hedge in flight longer than this: ignored; the legging guard may act
        },
        "legging": {
            "tolerance_usd": 15.0,     # |net delta| below this is not a naked leg
            "max_s": 30.0,             # naked longer than this (maker wait + an IOC): flatten the excess (IOC)
            "max_gap_bps": 15.0,       # or as soon as the price ran this far from the unhedged fills
            "cooldown_s": 300.0,       # no new entries after a forced flatten
        },
        "liq": {"warn_pct": 18.0, "reduce_pct": 8.0},   # entry floor = risk.min_liq_distance_pct
        "outage": {
            "feed_silent_s": 5.0,      # no market-data message from a venue this long: that venue is down
            "book_stale_s": 30.0,      # one market's book unchanged this long: no new orders in that market
            "account_stale_s": 90.0,   # account stream / reconcile older than this: down (testnet/live)
            "flatten_after_min": 60.0, # one venue down this long: flatten the reachable leg (0 = never)
        },
        "funding": {"poll_s": 60.0, "stale_s": 600.0},
        "plan_every_s": 60.0,
        "tick_s": 0.5,             # main loop: planning and TxFlow orders
        "safety_tick_s": 0.25,     # safety loop: STOP, hedges, legging guard (also woken by every fill)
        "exchange_leverage": 5,    # set on both venues at start: room for hedges; the bot's own cap binds
        "points": {"pool": 1_250_000, "platform_fee_bps": 3.0},
        # Loop 1 (dn_tuning.py): cost self-tuning inside hard bounds. OFF until a paper A/B says it helps.
        "tuning": {"enabled": False, "min_samples": 30, "max_samples": 120, "min_improve_bps": 0.3,
                   "max_fill_wait_s": 900.0, "window_h": 72.0, "eval_s": 60.0},
    },
    "paper": {"latency_hedge_ms": 300},   # Hyperliquid IOC round trip in paper
    "supervisor": {"quiet_s": 300, "restart_s": 30},
}


def default_config() -> dict:
    return copy.deepcopy(core._merge(core.DEFAULTS, DN_DEFAULTS))   # _merge shares sub-dicts the base lacks


def load_dn_config(path: str | os.PathLike | None = None, *, root: Path | None = None) -> dict:
    root = Path(root) if root else core.ROOT
    p = Path(path) if path else root / DN_CONFIG
    user = {}
    if p.exists():
        user = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    cfg = core._merge(default_config(), user)
    cfg["_root"] = str(root)
    cfg["_path"] = str(p)
    validate_dn(cfg)
    return cfg


def turnover(cfg: dict) -> dict:
    return {**TURNOVER[cfg["dn"]["turnover"]], **(cfg["dn"].get("turnover_override") or {})}


def validate_dn(cfg: dict) -> None:
    core.validate(cfg)
    if get_env(cfg["env"]).venue != "txflow":
        raise core.ConfigError(f"env must be a TxFlow exchange (txflow | txflow_testnet), not {cfg['env']!r}")
    d = cfg["dn"]
    hl = get_hl_env(d["hedge_env"])
    if hl.real_money != ENVS[cfg["env"]].real_money:
        raise core.ConfigError(f"env {cfg['env']} and hedge_env {hl.name} must both be real or both be test")
    if d["turnover"] not in TURNOVER:
        raise core.ConfigError(f"dn.turnover must be one of {sorted(TURNOVER)}")
    t = turnover(cfg)
    if t["min_hold_h"] < 1.0:
        raise core.ConfigError("dn min_hold_h must be >= 1 hour: positions are held for hours, never seconds")
    r = cfg["risk"]
    if d["notional_usd"] > r["max_gross_usd"] + 1e-9:
        raise core.ConfigError("dn.notional_usd exceeds risk.max_gross_usd")
    if d["entry"]["slice_usd"] > r["max_order_usd"] + 1e-9:
        raise core.ConfigError("dn.entry.slice_usd exceeds risk.max_order_usd")
    if not r["leverage_cap"] <= d["hedge"]["leverage_cap"] <= 4.0:
        raise core.ConfigError("dn.hedge.leverage_cap must be in [risk.leverage_cap, 4]")
    if d["hedge"]["mode"] not in ("maker_first", "taker"):
        raise core.ConfigError("dn.hedge.mode must be maker_first | taker")
    if d["hedge"]["mode"] == "maker_first" and d["legging"]["max_s"] < d["hedge"]["maker_wait_s"] + 5:
        raise core.ConfigError("dn.legging.max_s must exceed dn.hedge.maker_wait_s + 5 s (room for the IOC)")
    if d["hedge_capital_usd"] <= 0 or d["notional_usd"] > r["leverage_cap"] * d["hedge_capital_usd"] + 1e-9:
        raise core.ConfigError("dn.notional_usd exceeds leverage_cap x dn.hedge_capital_usd")
    if d["budget"]["weekly_cost_usd"] < 0:
        raise core.ConfigError("dn.budget.weekly_cost_usd must be >= 0 (0 = no budget)")
    if not 0 <= d["costs_bps"]["hedge_taker_share"] <= 1:
        raise core.ConfigError("dn.costs_bps.hedge_taker_share must be in [0, 1]")
    a = d["alloc"]
    if a["mode"] not in ("carry", "equal", "best"):
        raise core.ConfigError("dn.alloc.mode must be carry | equal | best")
    n = len(cfg["markets"])
    if a["mode"] == "carry" and not (0 <= a["min_weight"] * n <= 1.0 <= a["max_weight"] * n + 1e-9):
        raise core.ConfigError("dn.alloc weights cannot sum to 1 with these min/max weights")
    lg = d["legging"]
    if not (0 < lg["max_s"] <= 60 and lg["tolerance_usd"] >= 0):
        raise core.ConfigError("dn.legging.max_s must be in (0, 60] s")
    if d["hedge"]["min_usd"] < 10.0:
        raise core.ConfigError("dn.hedge.min_usd must be >= 10 (Hyperliquid minimum order)")
    if lg["tolerance_usd"] < d["hedge"]["min_usd"]:
        raise core.ConfigError("dn.legging.tolerance_usd must be >= dn.hedge.min_usd (a smaller residual cannot "
                               "be hedged, so it must not count as naked)")
    if d["entry"]["slice_usd"] < d["hedge"]["min_usd"]:
        raise core.ConfigError("dn.entry.slice_usd must be >= dn.hedge.min_usd")
    w_max = 1.0 if a["mode"] == "best" else (a["max_weight"] if a["mode"] == "carry" else 1.0 / n)
    if w_max * d["notional_usd"] > r["max_inventory_usd"] + 1e-9:
        raise core.ConfigError(f"one market could get {w_max * d['notional_usd']:.0f} USD (weight x notional) "
                               f"> risk.max_inventory_usd {r['max_inventory_usd']}")
    if not -1 <= int(d["entry"]["offset_ticks"]) <= 3:
        raise core.ConfigError("dn.entry.offset_ticks must be in [-1, 3]")
    if not 0 < d["hedge"]["max_spread_bps"] <= 25:
        raise core.ConfigError("dn.hedge.max_spread_bps must be in (0, 25]")
    if not 1 <= int(d["exchange_leverage"]) <= 10:
        raise core.ConfigError("dn.exchange_leverage must be 1..10")
    if d["outage"]["flatten_after_min"] < 0:
        raise core.ConfigError("dn.outage.flatten_after_min must be >= 0 (0 = never)")


def check_pair_gate(cfg: dict, mode: str, live_flag: bool) -> None:
    """The core gate (TxFlow env, `live: true`, --live, TxFlow written-permission flag) plus the hedge env."""
    core.check_live_gate(cfg, mode, live_flag)
    hl = HL_ENVS[cfg["dn"]["hedge_env"]]
    if mode == "paper":
        return
    if mode == "testnet" and hl.real_money:
        raise EnvError("testnet mode must hedge on hl_testnet, not real-money Hyperliquid")
    if mode == "live":
        if not hl.real_money:
            raise EnvError("live mode must hedge on real-money Hyperliquid (hl)")
        tx = cfg.get("txflow") or {}
        if tx.get("bot_permission_confirmed") is not True or not str(tx.get("permission_reference", "")).strip():
            # also enforced by the core gate (TxFlow venue); repeated so this module never depends on it
            raise EnvError("TxFlow live trading needs TxFlow's WRITTEN bot permission (Terms 3.1(l)): set "
                           "txflow.bot_permission_confirmed: true and txflow.permission_reference")


def channel(mode: str, cfg: dict | None = None) -> str:
    """Log file / console channel / journal folder. Paper runs from another config file get their own
    (dn-paper-<stem>), so variants can run side by side; testnet and live are one per machine."""
    stem = Path((cfg or {}).get("_path") or DN_CONFIG).stem
    if mode == "paper" and stem not in ("config.dn", "config"):
        return f"dn-paper-{stem.replace('config.dn-', '').replace('.', '-')}"
    return f"dn-{mode}"


def leg_risk_params(cfg: dict) -> dict:
    return copy.deepcopy(cfg["risk"])
