"""Config for the delta-neutral pair (TxFlow leg + hedge leg on Lighter-RH, or Hyperliquid as a fallback).

One YAML file (default config.dn.yaml, git-ignored) deep-merged over the core DEFAULTS and DN_DEFAULTS
below. `capital_usd` is the collateral on TxFlow and `dn.hedge_capital_usd` the collateral on the hedge venue.
The leverage of each leg is `dn.leverage`; the per-leg caps the core gate checks (gross, inventory, leverage)
are DERIVED from it and the collateral (leg_risk_params), so a config sets leverage and capital only.

Real money needs every key at once (check_pair_gate):
  config `live: true`  +  the --live flag  +  `txflow.bot_permission_confirmed: true` with a
  `txflow.permission_reference` (TxFlow Terms of Use 3.1(l): bots need written permission)  +
  env txflow (real) paired with a real hedge env (rh | hl). A test exchange is only ever paired with a test exchange.
"""
from __future__ import annotations

import copy
import math
import os
from pathlib import Path

import yaml

from .. import config as core
from ..dydx import DYDX_ENVS
from ..envs import ENVS, EnvError, get_env
from ..hyperliquid import HL_ENVS

DN_CONFIG = "config.dn.yaml"

# Turnover presets (docs/delta-neutral.md, cost-per-point table). Every preset holds positions for HOURS:
#   min_hold_h          a position (or a resize) is never reversed before this, except for risk
#   rebalance_every_h   scheduled re-weighting by carry (None: only flips that pay after costs)
TURNOVER = {
    "hold":   {"min_hold_h": 8.0, "rebalance_every_h": None},
    "daily":  {"min_hold_h": 4.0, "rebalance_every_h": 24.0},
    "active": {"min_hold_h": 2.0, "rebalance_every_h": 8.0},
}

# Hedge venues. Lighter on Robinhood Chain (the points venue, Standard account: 0/0 fees, 60 requests/min shared,
# taker and cancel delays) is the default; Hyperliquid stays as a fallback adapter.
LIGHTER_HEDGE = {"rh": "lighter", "rh_testnet": "lighter", "mainnet": "lighter", "testnet": "lighter"}
HEDGE_ENVS = {**LIGHTER_HEDGE, **{n: "hyperliquid" for n in HL_ENVS}}
HEDGE_FEES = {"lighter": (0.0, 0.0), "hyperliquid": (1.5, 4.5)}      # (maker, taker) bps, our tier
DERIVED_RISK = ("leverage_cap", "max_gross_usd", "max_inventory_usd", "min_liq_distance_pct")

DN_DEFAULTS: dict = {
    "mode": "paper",
    "env": "txflow",               # TxFlow exchange: txflow (real money) | txflow_testnet
    "live": False,
    "markets": ["BTC", "ETH", "SOL"],
    "capital_usd": 250.0,          # collateral on TxFlow (Jenson's pilot: $250 here + $250 on the hedge venue)
    "risk": {
        # leverage_cap, max_gross_usd, max_inventory_usd and min_liq_distance_pct are DERIVED per leg from
        # dn.leverage, the leg's collateral and dn.deleverage (leg_risk_params); setting them here is refused
        "leverage_cap": None, "max_gross_usd": None, "max_inventory_usd": None, "min_liq_distance_pct": None,
        "max_order_usd": 300.0,        # one order (TxFlow slices, hedges, unwinds)
        "daily_loss_usd": 10.0,        # PAIR: combined equity of both venues vs 00:00 UTC (2% of $500)
        "flatten_on_loss_halt": True,
        "max_dev_bps": 30.0,           # a post-only order further than this from the venue mid is refused
        "unwind": {"enabled": True, "trigger_frac": 0.9, "target_frac": 0.5, "max_slippage_bps": 15.0},
    },
    "limits": {
        "requests_per_min": 240,   # TxFlow /exchange allows 10/s per IP; the pair needs a few per minute
        "reserve": 40,
    },
    "dn": {
        "primary_env": None,       # None: the primary leg is TxFlow (`env`). dydx | dydx_testnet: dYdX v4, PAPER
                                   # ONLY for now (no dYdX order adapter; the XMR premium strategy, config.dn-xmr*)
        "hedge_env": "rh",         # rh (Lighter on Robinhood Chain, real) | rh_testnet | mainnet (Lighter, real) |
                                   # hl | hl_testnet (fallback)
        "hedge_l1_address": "",    # testnet/live on Lighter: the wallet that owns the Lighter account. An API key
                                   # can sign a secure withdrawal, and that only ever pays out to this wallet:
                                   # the bot refuses to start if the account's L1 address is anything else
        "hedge_capital_usd": 250.0,    # collateral on the hedge venue
        "leverage": {"txflow": 5.0, "hedge": 5.0},   # gross / leg equity the bot builds to, per leg; at most each
                                   # venue's max for every configured market (checked at start). 5x until Jenson's
                                   # manual setting is in
        "notional_usd": None,      # optional cap on |position| per leg, summed over markets; None = the leverage
                                   # times the smaller leg's collateral (x 0.95)
        "budget": {"weekly_cost_usd": 2.5},   # net cost (fees + legging + deleverage - funding) per epoch above this:
                                   # hold-only ($10 a week at $2k, scaled to the $500 pilot)
        "turnover": "daily",       # hold | daily | active (TURNOVER above)
        "alloc": {
            "mode": "carry",       # carry: weights follow the funding carry | equal | best (one market)
            "min_weight": 0.15,    # every configured market keeps at least this share (carry mode)
            "max_weight": 0.6,
            "rebalance_min_usd": 50.0,    # smaller target changes are not traded
            "mark_to_market": False,      # False: a held market counts at the dollars of its plan, i.e. at the
                                          # price the plan was written at. True: at the current price, so the cap
                                          # (95% of the leverage on the poorer leg) binds on what the position is
                                          # worth NOW: after a fall the pair is no longer cut below the cap, after
                                          # a rally it no longer drifts above it (paper, 3-6 Dec:
                                          # tools/dn_size_backtest.py)
        },
        "carry": {                 # slow on purpose (audit 4, M3): hourly funding is noisy, and every change
                                   # of mind costs a round trip
            "tau_h": 12.0,         # EMA of the funding difference (both venues fund hourly)
            "horizon_h": 72.0,     # enter only if the carry pays a full round trip within this holding time
            "exit_horizon_h": 24.0,   # leave when holding would cost more than one exit within this
            "directions": [1, -1],    # +1 long primary / short hedge, -1 the reverse: the XMR premium trade is [-1]
            "entry_margin_pct_h": 0.0,    # an entry also needs this much carry above the round-trip bar
            "exit_below_pct_h": None,     # set: also leave once the held carry has stayed below this for
                                          # flip_confirm_h hours (the premium collapsed), past the min hold
            "exit_tau_h": None,    # set: time that level on a faster EMA of the carry (None: the tau_h one)
            "exit_shortfall_pct": None,   # set: leave sooner once the carry given up under the level, summed
                                          # over the hours below it (%), reaches this (paying exits sooner)
            "seed_h": 0,           # > 0: start the carry EMAs from this many hours of settled funding history
                                   # (dYdX primary + Lighter hedge only) instead of the first poll
            "entry_confirm_h": 6.0,   # the carry's sign must have held this long before an entry ...
            "flip_confirm_h": 4.0,    # ... and before an exit
            "reentry_cooldown_h": 12.0,   # a market just left is not re-entered for this long
        },
        # FIXED-DIRECTION RULE (off while `directions` is empty). Lighter's hedge boost pays 2.5x weekly points on
        # a Robinhood Chain position hedged on Core, in the ONE direction its table names for the points week
        # (Friday to Thursday; docs.lighter.xyz, "Lighter on Robinhood Chain Points"). So the direction is given,
        # not chosen: a listed market is entered in it and held, with NO need for the carry to pay a round trip.
        # The carry only says whether holding is affordable: entered at min_carry_pct_h or better, left once it
        # has stayed one exit's cost (per carry.exit_horizon_h) below that for carry.flip_confirm_h, or when the
        # direction here changes (`boost <SYM> long|short|off` on the console, or this file and a restart).
        "boost": {
            "directions": {},      # market -> 1 (LONG the primary leg, short the hedge) | -1 (the reverse) | 0
            "min_carry_pct_h": 0.0,    # an entry needs this much carry in the given direction (%/h; 0 = it must
                                       # not pay funding away; -0.0005 accepts about $0.84 a week per $1,000)
            # THE HOURLY RULE (from 11 Dec 2026 Lighter names no weekly direction any more: the boosted direction
            # of each hour is the one that closes the funding gap between the two exchanges when the hour ends;
            # lbot/strategies/dn_gap.py has the text and the numbers). window_h > 0: every market listed in
            # `directions` follows the settled gap's sign instead of staying as given. Its direction there is only
            # where it starts (0 = nothing held until one direction leads). Lighter + Lighter pairs only
            "auto": {
                "window_h": 0,     # 0 = off. Else: hours of settled funding the count runs over (48)
                "lead": 6,         # the other direction must lead by MORE than this many hours of the window
            },
        },
        "costs_bps": {             # one-way cost per $ of TxFlow volume (both legs), used by the planner
            "tx_maker": 1.5,
            "primary": None,       # one-way cost of the primary leg when it is not TxFlow maker (dYdX taker: fee 5
                                   # + half a spread)
            "hedge_maker": None, "hedge_taker": None,   # None: the hedge venue's fees (Lighter Standard 0/0)
            "hedge_slip": 0.5,     # half-spread + impact of an IOC hedge
            "legging": 1.0,
            "hedge_taker_share": 0.3,   # planning guess: share of maker-first hedges that end as IOCs
        },
        "entry": {
            "slice_usd": 200.0,    # one resting TxFlow order at a time per market, at most this big
            "offset_ticks": -1,    # -1: one tick inside the spread when there is room; 0: join the touch;
                                   # k > 0: k ticks behind it. Tuned by loop 1 within [-1, 3] when tuning is on
            "mode": "maker",       # maker: post-only at the touch (TxFlow) | taker: IOCs within taker_slip_bps of the
                                   # touch, sized to the depth there (dYdX: maker fills are unsupported on its books)
            "taker_slip_bps": 40.0,
            "taker_depth_frac": 0.5,   # a taker slice takes at most this share of the size quoted ...
            "taker_touch_bps": 5.0,    # ... within this of the touch (the quotes that set the premium)
            "taker_gap_s": 0.0,    # least time between two taker slices on one market (the quotes refill)
            "reprice_ticks": 2,    # follow the touch when it moved this many ticks away
            "min_rest_s": 3.0,     # least time between two modifies of the resting order
            "basis_tau_s": 3600.0,    # EMA of TxFlow mid / hedge mid
            "basis_band_bps": 4.0,    # trade only while the basis is within this of its EMA
            "basis_warm_s": 300.0,    # no trading before the EMA has seen this much data
            # BASIS TIMING (tools/dn_basis.py): k = wait, at entries and voluntary exits, until the basis is k rolling
            # std in the order's favour (buy TxFlow when it is cheap vs its mean), at most basis_max_wait_min; null =
            # the band rule above. On 25-26 Oct the basis sd was 1.0-1.3 bps and reverted in 0.3-1.2 min, so this buys
            # about k bps an entry: it cannot pay a round trip on its own (docs/delta-neutral-report.md section 6)
            "basis_k": None,
            "basis_max_wait_min": 60.0,
            "basis_exit_on_revert": False,   # also leave a held market (after the min hold) once its basis is back
                                             # at the mean: a basis round trip, off (it cuts time in market)

        },
        "hedge": {
            "mode": "maker_first", # maker_first: rest at the hedge venue's touch, IOC only when it must; taker: IOC
            "maker_wait_s": 15.0,  # a maker hedge unfilled this long (from the naked start) becomes an IOC ...
            "maker_max_adverse_bps": 4.0,   # ... or as soon as the price ran this far against the naked leg
            "maker_reprice_bps": 0.5,      # follow the touch when it moved this far (ticks are tiny on Lighter)
            "maker_min_rest_s": 3.0,       # least time between two reprices (Lighter: 60 requests/min, shared)
            "taker_cap_usd_day": 2000.0,   # IOC hedge notional per UTC day above this: hold-only until tomorrow
            "min_usd": 11.0,       # both hedge venues refuse orders under $10
            "slip_bps": 5.0,       # IOC limit this far through the touch (Lighter-RH: ~1 bp spread, deep book)
            "retry_s": 1.0,
            "leverage_headroom": 1.25,   # a hedge may take the hedge leg to dn.leverage.hedge x this (entries
                                   # stop at dn.leverage.hedge; a hedge only ever removes pair risk)
            "max_spread_bps": 6.0, # no TxFlow entries/exits while the hedge market is wider than this
            "stale_s": 15.0,       # a hedge in flight longer than this: ignored; the legging guard may act
            "ghost_s": 3.0,        # a maker hedge still 'cancelling' after this: its answer was lost; ignored
        },
        "hedge_limits": {          # Lighter Standard: 60 requests a minute for EVERYTHING on the account
            "requests_per_min": 60,
            "reserve": 15,         # kept for urgent sends (IOC hedges, unwinds, cancels): maker hedges, reprices
                                   # and exits wait when only the reserve is left
            "count": "tx",         # tx: every transaction counts (conservative) | request: a batch counts once
        },
        "legging": {
            "tolerance_usd": 15.0,     # |net delta| below this is not a naked leg
            "max_s": 30.0,             # naked longer than this (maker wait + an IOC): flatten the excess (IOC)
            "max_gap_bps": 15.0,       # or as soon as the price ran this far from the unhedged fills
            "cooldown_s": 300.0,       # no new entries after a forced flatten
        },
        # AUTO-DELEVERAGE. Margin does not net across the two venues, so each leg's liquidation distance is
        # watched on its own. Threshold T = move_k x the market's realised 1 h move (high - low over the last
        # hour, TxFlow mid), within [min_pct, max_pct]. A leg below T: BOTH legs of every held market are trimmed
        # by the same factor (so the pair stays neutral) until every distance is back at T x target_headroom,
        # with maker orders; taker IOCs only if the distance keeps shrinking (below T x urgent_frac, or still
        # below T after maker_wait_s). Entries stop where the projected distance would fall under
        # T x entry_headroom.
        "deleverage": {
            "move_k": 3.0, "min_pct": 1.5, "max_pct": 25.0,
            "default_move_pct": 1.0,   # the 1 h move used until warm_min of prices are in
            "warm_min": 15.0,
            "target_headroom": 1.25, "entry_headroom": 1.5,
            "urgent_frac": 0.6, "maker_wait_s": 120.0,
            "recheck_s": 30.0,         # least time between two trims (the venue re-prices margin)
        },
        # Maintenance margin used for projections (and the paper venues). The hedge venue's own rates are read from
        # it at start where it publishes them (Lighter: maintenance_margin_fraction per market).
        "mmr": {"txflow": 0.012, "hedge": 0.012},
        # COLLATERAL-IMBALANCE ALERT: one leg's free margin ((equity - gross / leverage) / equity) below low_free_pct
        # while the other's is above high_free_pct: ctl status, the monitor and the log say how much to move where.
        # Transfers are manual: the bot never moves funds and never holds a withdrawal-capable key.
        "collateral": {"low_free_pct": 10.0, "high_free_pct": 30.0, "alert_every_min": 30.0},
        # Hedge-book depth cap: one market's notional <= max_frac x the thinner side of the hedge book within
        # within_bps (EMA, tau_min). Lighter-RH on 25 Oct: > $1M a side within 5 bps on BTC/ETH, > $130k on SOL.
        "depth": {"within_bps": 10.0, "max_frac": 0.25, "tau_min": 30.0},
        # WEEKLY GENUINE-ACTIVITY FLOOR (TxFlow: "a minimum amount of genuine trading in an epoch" to qualify;
        # threshold unpublished). Off at 0. When on, TxFlow volume is paced evenly over the epoch with carry-backed
        # trades only: rotating a slice between markets toward their carry weights, or growing a paying market
        # into free room, at most one slice per min_gap_h, never the same market back and forth. Nothing that
        # pays: the floor stays unmet and the journal says so (relax_entry_pct_h > 0 lets it enter the best carry
        # that falls short of a round trip by at most that much). Its cost counts in the weekly budget; every
        # such order is journalled with the reason "activity-floor".
        "activity": {"weekly_usd": 0.0, "slice_usd": 200.0, "min_gap_h": 3.0, "relax_entry_pct_h": 0.0},
        "outage": {
            "feed_silent_s": 5.0,      # no market-data message from a venue this long: that venue is down
            "book_stale_s": 30.0,      # one market's book unchanged this long: no new orders in that market
            "account_stale_s": 90.0,   # account stream / reconcile older than this: down (testnet/live)
            "flatten_after_min": 60.0, # one venue down this long: flatten the reachable leg (0 = never)
        },
        "funding": {
            "poll_s": 60.0, "stale_s": 600.0,
            "settled": False,      # Lighter + Lighter pairs: book each hour's funding at what the two exchanges
                                   # SETTLED (/api/v1/fundings), read a little after the hour, instead of the rate
                                   # polled before it (11 Dec 07:00: polled +0.0006 %/h, settled +0.0007). Hours a
                                   # paper bot slept through or was down for are booked afterwards the same way
            "settle_wait_s": 900.0,    # no settled record after this long: the polled rate is booked, as before
        },
        "loss_confirm_s": 20.0,    # the pair daily loss must hold this long (on trusted marks) before the halt
        "plan_every_s": 60.0,
        "tick_s": 0.5,             # main loop: planning and TxFlow orders
        "safety_tick_s": 0.25,     # safety loop: STOP, hedges, legging guard (also woken by every fill)
        "exchange_leverage": None, # venue leverage set at start; None: dn.leverage x 1.25 rounded up (room for
                                   # hedges), capped at the venue's max. The bot's own caps bind first
        "points": {"pool": 1_250_000, "platform_fee_bps": 3.0},
        # Loop 1 (dn_tuning.py): cost self-tuning inside hard bounds. OFF until a paper A/B says it helps.
        "tuning": {"enabled": False, "min_samples": 30, "max_samples": 120, "min_improve_bps": 0.3,
                   "max_fill_wait_s": 900.0, "window_h": 72.0, "eval_s": 60.0},
    },
    # latency_hedge_ms: Hyperliquid IOC round trip in paper (Lighter: from its env delays).
    # eat_s (optional, default 30): seconds a quote taken by a paper IOC stays out of the mirrored book; 0 = off.
    # resume: false = every paper start opens two new accounts at their opening balances (as it always did).
    #   true = the two simulated accounts, the plan and the run's end time are saved in state/, and a restart goes
    #   on from them: after a crash, after the computer slept or restarted, after a STOP. A saved run is dropped
    #   for a fresh one when its end time has passed, when `run --fresh` asks for it, or when the markets, the
    #   opening balances or the exchanges in the config changed. Paper only: live and testnet read the venues
    "paper": {"latency_hedge_ms": 300, "resume": False},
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
    for k in DERIVED_RISK:
        if (user.get("risk") or {}).get(k) is not None:
            raise core.ConfigError(f"risk.{k} is derived for the pair bot: set dn.leverage (and capital) instead")
    cfg = core._merge(default_config(), user)
    cfg["_root"] = str(root)
    cfg["_path"] = str(p)
    validate_dn(cfg)
    return cfg


def turnover(cfg: dict) -> dict:
    return {**TURNOVER[cfg["dn"]["turnover"]], **(cfg["dn"].get("turnover_override") or {})}


def hedge_venue(cfg: dict) -> str:
    """lighter | hyperliquid, from dn.hedge_env."""
    return HEDGE_ENVS[cfg["dn"]["hedge_env"]]


def primary_venue(cfg: dict) -> str:
    """txflow | dydx | lighter (an account on a Lighter exchange: the hedge leg's other exchange, e.g. Robinhood
    Chain against Core for Lighter's hedge boost, or a second account on the hedge leg's own exchange)."""
    pe = cfg["dn"].get("primary_env")
    return "dydx" if pe in DYDX_ENVS else "lighter" if pe in LIGHTER_HEDGE else "txflow"


def same_book(cfg: dict) -> bool:
    """Both legs rest on ONE order book (two Lighter accounts on one exchange): the legs could trade with each
    other, so the controller refuses any order of one leg that could match a resting order of the other.
    Lighter on Robinhood Chain and Lighter Core are two exchanges with two books: not this."""
    return primary_venue(cfg) == "lighter" and cfg["dn"].get("primary_env") == cfg["dn"].get("hedge_env")


def boost_on(cfg: dict) -> bool:
    """The fixed-direction rule (dn.boost.directions non-empty): each market's direction is GIVEN, not chosen by
    the carry. Written for Lighter's hedge boost, whose table names the direction for each points week."""
    return bool((cfg["dn"].get("boost") or {}).get("directions"))


def boost_auto(cfg: dict) -> tuple[int, int] | None:
    """(window_h, lead) of the hourly rule (dn.boost.auto), or None while it is off: then the directions stay as
    given. On, each listed market's direction follows the settled funding gap's sign (lbot/strategies/dn_gap.py)."""
    a = (cfg["dn"].get("boost") or {}).get("auto") or {}
    w = int(a.get("window_h") or 0)
    return (w, int(a.get("lead") or 0)) if w > 0 and boost_on(cfg) else None


def two_lighter_exchanges(cfg: dict) -> bool:
    """Both legs are Lighter accounts on two DIFFERENT Lighter exchanges (Robinhood Chain against Core): the only
    pairs with a settled funding history on both legs and a funding gap between them."""
    return primary_venue(cfg) == "lighter" and hedge_venue(cfg) == "lighter" and not same_book(cfg)


def settled_feed(cfg: dict) -> bool:
    """Whether the bot reads the exchanges' settled hourly funding: to book it (dn.funding.settled), to follow
    the hourly rule (dn.boost.auto), or both. It also counts the boosted hours from it."""
    return bool(cfg["dn"]["funding"].get("settled")) or boost_auto(cfg) is not None


def paper_run_key(cfg: dict) -> dict:
    """paper.resume: what makes a saved paper run THIS config's run. A change to any of these (other markets,
    other opening balances, other exchanges) starts a fresh run instead of continuing the saved one. Leverage,
    direction and tuning may change in the middle of a run: the pair adapts to them as it would on a venue."""
    d = cfg["dn"]
    return {"markets": [str(m) for m in cfg["markets"]], "capital_usd": float(cfg["capital_usd"]),
            "hedge_capital_usd": float(d["hedge_capital_usd"]), "env": cfg["env"],
            "primary_env": d.get("primary_env"), "hedge_env": d["hedge_env"]}


def primary_real_money(cfg: dict) -> bool:
    pe = cfg["dn"].get("primary_env")
    if pe in DYDX_ENVS:
        return DYDX_ENVS[pe].real_money
    return ENVS[pe if pe in LIGHTER_HEDGE else cfg["env"]].real_money


def hedge_real_money(name: str) -> bool:
    return ENVS[name].real_money if name in LIGHTER_HEDGE else HL_ENVS[name].real_money


def hedge_fees(cfg: dict) -> tuple[float, float]:
    """(maker, taker) bps on the hedge venue: costs_bps.hedge_maker/_taker, else the venue's (our tier)."""
    c, (mk, tk) = cfg["dn"]["costs_bps"], HEDGE_FEES[hedge_venue(cfg)]
    return (mk if c.get("hedge_maker") is None else float(c["hedge_maker"]),
            tk if c.get("hedge_taker") is None else float(c["hedge_taker"]))


def leverage(cfg: dict, leg: str) -> float:
    lv = cfg["dn"]["leverage"]
    if leg == "txflow":                              # the primary leg ("primary" is accepted as its name too)
        return float(lv.get("primary", lv.get("txflow")))
    return float(lv["hedge"])


def leg_capital(cfg: dict, leg: str) -> float:
    return float(cfg["capital_usd"] if leg == "txflow" else cfg["dn"]["hedge_capital_usd"])


def pair_notional(cfg: dict) -> float:
    """Most |position| per leg (summed over markets) the config allows: leverage x collateral x 0.95 on the
    smaller leg, and dn.notional_usd when set. At run time the controller re-applies it to live equity."""
    n = min(leverage(cfg, l) * leg_capital(cfg, l) * 0.95 for l in ("txflow", "hedge"))
    if cfg["dn"].get("notional_usd") is not None:
        n = min(n, float(cfg["dn"]["notional_usd"]))
    return n


def exchange_leverage(cfg: dict, leg: str, venue_max: float | None = None) -> int:
    """Venue leverage to set at start: dn.exchange_leverage, else the bot's leverage x the hedge headroom rounded
    up; never above the venue's max for the market."""
    want = cfg["dn"].get("exchange_leverage")
    if want is None:
        want = math.ceil(leverage(cfg, leg) * float(cfg["dn"]["hedge"]["leverage_headroom"]) - 1e-9)
    want = max(1, int(want))
    return want if venue_max is None else min(want, int(venue_max))


def _core_view(cfg: dict) -> dict:
    """The core validator checks the market maker's caps (3x ceiling and all). The pair's leverage, gross and
    inventory are derived and checked in validate_dn, so the core sees placeholders that satisfy it."""
    c = copy.deepcopy(cfg)
    c["risk"].update({"leverage_cap": 1.0, "max_gross_usd": c["capital_usd"], "max_inventory_usd": c["capital_usd"],
                      "min_liq_distance_pct": 0.0})
    if c["dn"].get("primary_env") in {**DYDX_ENVS, **LIGHTER_HEDGE}:   # the core wants a quoting reference per
        for m in c["markets"]:        # market; these pairs have none (a TxFlow pair keeps the check; audit 8, L3)
            c["ref"]["symbols"].setdefault(m, {"hyperliquid": m})
    return c


def validate_dn(cfg: dict) -> None:
    core.validate(_core_view(cfg))
    pe = cfg["dn"].get("primary_env")
    if pe is not None and pe not in DYDX_ENVS and pe not in LIGHTER_HEDGE:
        raise core.ConfigError(f"dn.primary_env must be null (TxFlow) or one of "
                               f"{sorted([*DYDX_ENVS, *LIGHTER_HEDGE])}")
    if pe in LIGHTER_HEDGE and cfg["dn"]["hedge_env"] not in LIGHTER_HEDGE:
        raise core.ConfigError(f"a Lighter primary leg (dn.primary_env {pe}) hedges on a Lighter exchange: "
                               f"dn.hedge_env must be one of {sorted(LIGHTER_HEDGE)}, not "
                               f"{cfg['dn']['hedge_env']!r}")
    if pe is None and get_env(cfg["env"]).venue != "txflow":
        raise core.ConfigError(f"env must be a TxFlow exchange (txflow | txflow_testnet), not {cfg['env']!r}")
    d = cfg["dn"]
    if d["hedge_env"] not in HEDGE_ENVS:
        raise core.ConfigError(f"dn.hedge_env must be one of {sorted(HEDGE_ENVS)}")
    if hedge_real_money(d["hedge_env"]) != primary_real_money(cfg):
        raise core.ConfigError(f"env {pe or cfg['env']} and hedge_env {d['hedge_env']} must both be real or both "
                               f"be test")
    if d["turnover"] not in TURNOVER:
        raise core.ConfigError(f"dn.turnover must be one of {sorted(TURNOVER)}")
    t = turnover(cfg)
    if t["min_hold_h"] < 1.0:
        raise core.ConfigError("dn min_hold_h must be >= 1 hour: positions are held for hours, never seconds")
    r = cfg["risk"]
    if not set(d["carry"].get("directions") or []) <= {1, -1} or not d["carry"].get("directions"):
        raise core.ConfigError("dn.carry.directions must be a non-empty subset of [1, -1]")
    if d["entry"].get("mode", "maker") not in ("maker", "taker"):
        raise core.ConfigError("dn.entry.mode must be maker | taker")
    if d["entry"].get("mode") == "taker" and pe not in DYDX_ENVS:
        raise core.ConfigError("dn.entry.mode taker is for a dYdX primary leg only (TxFlow and Lighter entries rest "
                               "as makers)")
    if pe is None and d["hedge_env"] in ("mainnet", "testnet"):
        raise core.ConfigError("a TxFlow primary hedges on Lighter-RH (rh | rh_testnet) or Hyperliquid; Lighter "
                               "mainnet/testnet hedges are for a dYdX primary")
    if not (0 < float(d["entry"]["taker_slip_bps"]) <= 200 and 0 < float(d["entry"]["taker_depth_frac"]) <= 1):
        raise core.ConfigError("dn.entry.taker_slip_bps must be in (0, 200], taker_depth_frac in (0, 1]")
    if d["entry"].get("mode") == "taker" and float(d["hedge"]["stale_s"]) < 5:
        raise core.ConfigError("dn.hedge.stale_s must be >= 5 s in taker mode (an IOC younger than that blocks the "
                               "next one)")
    if not (0 < float(d["entry"]["taker_touch_bps"]) <= float(d["entry"]["taker_slip_bps"])
            and 0 <= float(d["entry"]["taker_gap_s"]) <= 600):
        raise core.ConfigError("dn.entry.taker_touch_bps must be in (0, taker_slip_bps], taker_gap_s in [0, 600]")
    cp = d["carry"]
    # 12 Dec audit, config-2: the planner divides by both horizons (Planner.net_rate, Planner.exit_threshold), so 0
    # made every plan raise ZeroDivisionError and a negative value flips the sign of the entry and exit bars.
    for k in ("horizon_h", "exit_horizon_h"):
        try:
            v = float(cp.get(k))                        # read with float() by the planner, so the same here
        except (TypeError, ValueError):
            v = math.nan
        if not 0 < v < math.inf:
            raise core.ConfigError(f"dn.carry.{k} must be a positive, finite number of hours, not {cp.get(k)!r}")
    if cp.get("exit_tau_h") is not None and not 0 < float(cp["exit_tau_h"]) <= float(cp["tau_h"]):
        raise core.ConfigError("dn.carry.exit_tau_h must be in (0, tau_h] (or null: the tau_h EMA)")
    if cp.get("exit_shortfall_pct") is not None and (cp.get("exit_below_pct_h") is None
                                                     or not float(cp["exit_shortfall_pct"]) > 0):
        raise core.ConfigError("dn.carry.exit_shortfall_pct must be > 0 and needs exit_below_pct_h")
    if not 0 <= float(cp.get("seed_h") or 0) <= 24 * 60:
        raise core.ConfigError("dn.carry.seed_h must be in [0, 1440]")
    for leg in ("txflow", "hedge"):
        lev = d["leverage"].get(leg) if leg == "hedge" else d["leverage"].get("primary", d["leverage"].get("txflow"))
        if lev is None or not 1.0 <= float(lev) <= 50.0:
            raise core.ConfigError(f"dn.leverage.{leg} must be in [1, 50] (each venue's own max is checked at start)")
        # 12 Dec audit, config-1: written so that NaN and .inf are refused too (NaN fails `<= 0`)
        if not 0 < leg_capital(cfg, leg) < math.inf:
            raise core.ConfigError("capital_usd and dn.hedge_capital_usd must be positive and finite")
    if d.get("notional_usd") is not None and not 0 < float(d["notional_usd"]) < math.inf:
        raise core.ConfigError("dn.notional_usd must be positive (or null: leverage x collateral)")
    if not 1.0 <= float(d["hedge"]["leverage_headroom"]) <= 1.5:
        raise core.ConfigError("dn.hedge.leverage_headroom must be in [1, 1.5]")
    if d["entry"]["slice_usd"] > r["max_order_usd"] + 1e-9:
        raise core.ConfigError("dn.entry.slice_usd exceeds risk.max_order_usd")
    if d["hedge"]["mode"] not in ("maker_first", "taker"):
        raise core.ConfigError("dn.hedge.mode must be maker_first | taker")
    if d["hedge"]["mode"] == "maker_first" and d["legging"]["max_s"] < d["hedge"]["maker_wait_s"] + 5:
        raise core.ConfigError("dn.legging.max_s must exceed dn.hedge.maker_wait_s + 5 s (room for the IOC)")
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
    if not isinstance(a.get("mark_to_market", False), bool):
        raise core.ConfigError("dn.alloc.mark_to_market must be true or false")
    b = d.get("boost") or {}
    bd = b.get("directions") or {}
    if not isinstance(bd, dict) or any(s not in cfg["markets"] for s in bd) \
            or any(isinstance(v, bool) or v not in (1, -1, 0) for v in bd.values()):
        raise core.ConfigError("dn.boost.directions maps markets listed in `markets` to 1 (long the primary leg, "
                               "short the hedge), -1 (the reverse) or 0 (not held)")
    if bd and a["mode"] != "equal":
        raise core.ConfigError("dn.boost.directions needs dn.alloc.mode equal: the direction is given, so the carry "
                               "cannot weight the markets")
    if not -1.0 <= float(b.get("min_carry_pct_h") or 0.0) <= 1.0:
        raise core.ConfigError("dn.boost.min_carry_pct_h is a funding carry in percent per hour (within [-1, 1])")
    au = b.get("auto") or {}
    w, lead = au.get("window_h") or 0, au.get("lead") or 0
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (w, lead)) or not 0 <= w <= 720 \
            or not (0 <= lead < w or (w == 0 and lead >= 0)):
        raise core.ConfigError("dn.boost.auto: window_h is a whole number of hours in [0, 720] (0 = off) and lead a "
                               "whole number of hours in [0, window_h)")
    if w and not bd:
        raise core.ConfigError("dn.boost.auto needs dn.boost.directions: the markets it runs, each with the "
                               "direction it starts in")
    fu = d["funding"]
    if not isinstance(fu.get("settled", False), bool) or not 30 <= float(fu.get("settle_wait_s", 900.0)) <= 3300:
        raise core.ConfigError("dn.funding.settled must be true or false, settle_wait_s in [30, 3300] s")
    if (w or fu.get("settled")) and not two_lighter_exchanges(cfg):
        raise core.ConfigError("dn.boost.auto and dn.funding.settled need both legs on Lighter, on two different "
                               "Lighter exchanges (dn.primary_env rh with dn.hedge_env mainnet): they read the "
                               "settled funding of both")
    lg = d["legging"]
    if not (0 < lg["max_s"] <= 60 and lg["tolerance_usd"] >= 0):
        raise core.ConfigError("dn.legging.max_s must be in (0, 60] s")
    if d["hedge"]["min_usd"] < 10.0:
        raise core.ConfigError("dn.hedge.min_usd must be >= 10 (both hedge venues' minimum order)")
    # 13 Dec audit, risk-4: a bounded range, so that .inf and .nan fail too (an infinite tolerance: no leg ever naked,
    # the legging guard off). Above one order, a whole order could stay naked for good
    if not d["hedge"]["min_usd"] <= lg["tolerance_usd"] <= r["max_order_usd"]:
        raise core.ConfigError("dn.legging.tolerance_usd must be within [dn.hedge.min_usd, risk.max_order_usd] (a "
                               "smaller residual cannot be hedged, so it must not count as naked)")
    if d["entry"]["slice_usd"] < d["hedge"]["min_usd"]:
        raise core.ConfigError("dn.entry.slice_usd must be >= dn.hedge.min_usd")
    e = d["entry"]
    if e.get("basis_k") is not None and not (0 <= float(e["basis_k"]) <= 4 and float(e["basis_max_wait_min"]) >= 1):
        raise core.ConfigError("dn.entry.basis_k must be in [0, 4] (or null) with basis_max_wait_min >= 1")
    if not -1 <= int(d["entry"]["offset_ticks"]) <= 3:
        raise core.ConfigError("dn.entry.offset_ticks must be in [-1, 3]")
    if not 0 < d["hedge"]["max_spread_bps"] <= 25:
        raise core.ConfigError("dn.hedge.max_spread_bps must be in (0, 25]")
    if d.get("exchange_leverage") is not None and not 1 <= int(d["exchange_leverage"]) <= 50:
        raise core.ConfigError("dn.exchange_leverage must be 1..50 (or null)")
    if not 0 <= float(d["loss_confirm_s"]) <= 120:
        raise core.ConfigError("dn.loss_confirm_s must be in [0, 120] s")
    if d["outage"]["flatten_after_min"] < 0:
        raise core.ConfigError("dn.outage.flatten_after_min must be >= 0 (0 = never)")
    dl = d["deleverage"]
    if not (dl["move_k"] > 0 and 0 < dl["min_pct"] <= dl["max_pct"] and dl["default_move_pct"] > 0
            and dl["target_headroom"] >= 1.0 and dl["entry_headroom"] >= dl["target_headroom"]
            and 0 < dl["urgent_frac"] < 1 and 10 <= dl["maker_wait_s"] <= 3600 and 5 <= dl["recheck_s"] <= 3600):
        # (13 Dec audit, risk-4: bounded above, so that .inf fails: a maker trim never went taker, a stalled one
        # was never cleared, and no second trim started unless the distance got worse)
        raise core.ConfigError("dn.deleverage: move_k > 0, 0 < min_pct <= max_pct, entry_headroom >= "
                               "target_headroom >= 1, 0 < urgent_frac < 1, maker_wait_s in [10, 3600] s, "
                               "recheck_s in [5, 3600] s")
    for leg in ("txflow", "hedge"):
        lev = leverage(cfg, leg)
        mmr = float(d["mmr"].get("primary", d["mmr"]["txflow"]) if leg == "txflow" else d["mmr"]["hedge"])
        if not 0 < mmr < 0.2:
            raise core.ConfigError("dn.mmr values must be in (0, 0.2)")
        if (1.0 / lev - mmr) * 100.0 < dl["min_pct"] * dl["entry_headroom"]:
            raise core.ConfigError(f"dn.leverage.{leg} {lev:g}x leaves {(1 / lev - mmr) * 100:.1f}% to liquidation "
                                   f"at full size, under the entry floor {dl['min_pct'] * dl['entry_headroom']:.1f}%")
    c = d["collateral"]
    if not 0 <= c["low_free_pct"] < c["high_free_pct"] <= 100:
        raise core.ConfigError("dn.collateral: 0 <= low_free_pct < high_free_pct <= 100")
    if not (d["depth"]["within_bps"] > 0 and 0 < d["depth"]["max_frac"] <= 1):
        raise core.ConfigError("dn.depth: within_bps > 0, 0 < max_frac <= 1")
    act = d["activity"]
    if act["weekly_usd"] < 0 or act["min_gap_h"] < 1.0 or act["relax_entry_pct_h"] < 0:
        raise core.ConfigError("dn.activity: weekly_usd >= 0, min_gap_h >= 1 (spread over the epoch), "
                               "relax_entry_pct_h >= 0")
    if act["weekly_usd"] > 0 and not d["hedge"]["min_usd"] <= act["slice_usd"] <= r["max_order_usd"]:
        raise core.ConfigError("dn.activity.slice_usd must be within [dn.hedge.min_usd, risk.max_order_usd]")
    if d["carry"].get("reentry_cooldown_h", 0.0) < 0 or not d["hedge"]["ghost_s"] > 0:
        raise core.ConfigError("dn.carry.reentry_cooldown_h must be >= 0 and dn.hedge.ghost_s > 0")
    hlim = d["hedge_limits"]
    if not (1 <= hlim["requests_per_min"] <= 60 and 0 <= hlim["reserve"] < hlim["requests_per_min"]
            and hlim["count"] in ("tx", "request")):
        raise core.ConfigError("dn.hedge_limits: requests_per_min 1..60, 0 <= reserve < it, count tx|request")
    if not isinstance((cfg.get("paper") or {}).get("resume", False), bool):
        raise core.ConfigError("paper.resume must be true or false")
    eat = (cfg.get("paper") or {}).get("eat_s", 0.0)          # 12 Dec audit, paper-4 (default: dn_app.PAPER_EAT_S)
    if isinstance(eat, bool) or not isinstance(eat, (int, float)) or not 0 <= eat < float("inf"):
        raise core.ConfigError("paper.eat_s must be a number of seconds >= 0")


def check_venue_leverage(cfg: dict, leg: str, max_by_market: dict[str, float]) -> None:
    """At start, from the venue's own market data: refuse a leverage above the venue's max for any market."""
    lev = leverage(cfg, leg)
    for s in cfg["markets"]:
        mx = max_by_market.get(s)
        if mx is None:
            raise EnvError(f"{leg}: no max leverage published for {s}")
        if lev > mx + 1e-9:
            raise EnvError(f"dn.leverage.{leg} {lev:g}x is above the venue's max {mx:g}x for {s}")


def check_pair_gate(cfg: dict, mode: str, live_flag: bool) -> None:
    """The core gate (TxFlow env, `live: true`, --live, TxFlow written-permission flag) plus the hedge env."""
    if primary_venue(cfg) == "lighter":
        if mode != "paper":
            raise EnvError("a Lighter primary leg is paper only: its account's credentials and order adapter are "
                           "not wired yet")
        return
    if primary_venue(cfg) == "dydx":
        if mode != "paper":
            raise EnvError("the dYdX leg is paper only: there is no dYdX order adapter yet")
        dy = cfg.get("dydx") or {}
        if mode == "live" and (dy.get("eligibility_confirmed") is not True
                               or not str(dy.get("eligibility_reference", "")).strip()):
            raise EnvError("dYdX live needs `dydx.eligibility_confirmed: true` and `dydx.eligibility_reference`, set "
                           "by Jenson after reading dYdX's restricted-region clause")
        return
    core.check_live_gate(_core_view(cfg), mode, live_flag)
    real = hedge_real_money(cfg["dn"]["hedge_env"])
    if mode == "paper":
        return
    if mode == "testnet" and real:
        raise EnvError("testnet mode must hedge on a test exchange (rh_testnet | hl_testnet)")
    if mode == "live":
        if not real:
            raise EnvError("live mode must hedge on a real-money exchange (rh | hl)")
        if hedge_venue(cfg) != "lighter":
            raise EnvError("the Hyperliquid hedge adapter is a paper/testnet fallback: it has open audit-4 findings "
                           "(H1 ghost resting orders, M1b unknown resting orders); live hedges go to Lighter-RH")
        tx = cfg.get("txflow") or {}
        if tx.get("bot_permission_confirmed") is not True or not str(tx.get("permission_reference", "")).strip():
            # also enforced by the core gate (TxFlow venue); repeated so this module never depends on it
            raise EnvError("TxFlow live trading needs TxFlow's WRITTEN bot permission (Terms 3.1(l)): set "
                           "txflow.bot_permission_confirmed: true and txflow.permission_reference")


def channel(mode: str, cfg: dict | None = None) -> str:
    """Log file / console channel / journal folder. Paper runs from another config file get their own
    (dn-paper-<stem>), so variants can run side by side; testnet and live are one per machine.

    12 Dec audit, config-3: the old mapping (drop every 'config.dn-', dots to dashes) gave config.dn-x-y.yaml,
    config.dn-x.y.yaml and x-y.yaml one channel, so they shared a mutex, log, journal and state. The usual name,
    config.dn-<name>.yaml with no dot in <name>, keeps its channel exactly as before (dn-paper-<name>: the running
    bots' state, journal and lock depend on it). Any other stem now keeps its dots, which no usual name can
    produce: dn-paper-<name> when it starts with config.dn- and <name> has a dot, else dn-paper.<stem>. The same
    file name in two folders still shares a channel (.stem drops the folder)."""
    stem = Path((cfg or {}).get("_path") or DN_CONFIG).stem
    if mode == "paper" and stem not in ("config.dn", "config"):
        if stem.startswith("config.dn-"):
            return f"dn-paper-{stem[len('config.dn-'):]}"
        return f"dn-paper.{stem}"
    return f"dn-{mode}"


def leg_risk_params(cfg: dict, leg: str | None = None) -> dict:
    """The core gate's caps for one leg (leg None: the pair-level manager, which only uses the loss limit):
    leverage = dn.leverage of the leg (the hedge leg x hedge.leverage_headroom: a hedge only removes pair risk),
    gross = that x the leg's collateral, one market = alloc.max_weight x the pair notional, liquidation floor =
    dn.deleverage.min_pct (the dynamic floor is the pair's entry blocker)."""
    r = copy.deepcopy(cfg["risk"])
    d = cfg["dn"]
    legs = ("txflow", "hedge") if leg is None else (leg,)
    lev = max(leverage(cfg, l) * (float(d["hedge"]["leverage_headroom"]) if l == "hedge" else 1.0) for l in legs)
    w_max = 1.0 if d["alloc"]["mode"] == "best" else (d["alloc"]["max_weight"] if d["alloc"]["mode"] == "carry"
                                                       else 1.0 / len(cfg["markets"]))
    inv = min(1.0, w_max) * pair_notional(cfg) * (1.05 if leg == "hedge" else 1.0)
    r.update({"leverage_cap": lev, "max_gross_usd": lev * max(leg_capital(cfg, l) for l in legs),
              "max_inventory_usd": inv, "min_liq_distance_pct": float(d["deleverage"]["min_pct"])})
    return r


def leg_cfg(cfg: dict, leg: str, venue_max: float | None = None) -> dict:
    """The config an order ADAPTER of one leg sees: risk.leverage_cap and dn.exchange_leverage are the venue
    leverage to set at start (the adapters read one or the other)."""
    c = copy.deepcopy(cfg)
    lev = exchange_leverage(cfg, leg, venue_max)
    c["risk"] = leg_risk_params(cfg, leg)
    c["risk"]["leverage_cap"] = float(lev)
    c["dn"]["exchange_leverage"] = lev
    return c
