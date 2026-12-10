"""Lighter's hourly Hedge boost: which direction counts in an hour, and the rule the pair follows.

The rule text (docs.lighter.xyz, "Lighter on Robinhood Chain Points", in force from 11 Dec 2026 00:00 UTC): the
boosted direction "is determined for each hour separately based on the direction which closes the funding gap
between the two venues at the end of the hour (when funding is paid)". Read here as:

    gap = funding on the PRIMARY leg's exchange - funding on the HEDGE leg's exchange   (%/h, + = longs pay)
    gap > 0   the primary's perp is the dearer one: SHORT primary / long hedge closes the gap   -> direction -1
    gap < 0   LONG primary / short hedge                                                       -> direction +1
    gap = 0   no direction closes anything: counted apart ("no gap"); how Lighter treats it is not published

The boosted direction is also the one that EARNS the gap that hour (it is short where longs pay more).

Nobody knows an hour's direction before the hour ends, and turning the pair round costs a close and an open on
both legs: about 7 bps of the position (paper runs of 29 Nov - 11 Dec). Settled funding of 8 liquid crypto markets,
23 Oct - 10 Dec 2026 (tools/dn_gap_backtest.py): following every change of sign turned 10 times a week and lost $6
per $1,000 a week, and knowing each hour's sign in advance would have lost the same. So the pair holds ONE
direction per market and changes it only on a clear lead:

    over the last `window_h` settled hours, count the hours the gap was positive minus the hours it was negative;
    more than `lead` in favour of the other direction: change; otherwise keep the direction it has.

With 48 h and a lead of 6 that was a change every week or two, in the boosted direction for about three quarters
of the hours hindsight would have had, and the funding it earned paid for the changes. Hours without a gap
dominate on BTC (seven in ten), so the MARKET decides how many hours can be boosted at all
(docs/delta-neutral.md, section 11).
"""
from __future__ import annotations

from typing import Iterable, Sequence

EPS = 1e-9          # settled rates come with 4 decimals of a percent: anything smaller is no gap


def gap_sign(gap: float | None) -> int:
    """+1: the primary's funding is the higher one, -1: the hedge's, 0: no gap (or not known)."""
    if gap is None:
        return 0
    return 1 if gap > EPS else -1 if gap < -EPS else 0


def boosted_dir(gap: float | None) -> int:
    """The PRIMARY leg's side that closes this gap: -1 short, +1 long, 0 when there is no gap."""
    return -gap_sign(gap)


def lead_of(signs: Iterable[int]) -> int:
    """Hours with a positive gap minus hours with a negative one."""
    return sum(1 if s > 0 else -1 if s < 0 else 0 for s in signs)


def majority_dir(signs: Sequence[int], prev: int, lead: int) -> tuple[int, int]:
    """(direction, lead) after the window's hours `signs`: the other direction needs MORE than `lead` hours in
    its favour, otherwise `prev` stays (also a `prev` of 0: nothing is held until one direction leads)."""
    acc = lead_of(signs)
    if acc > lead:
        return -1, acc
    if acc < -lead:
        return 1, acc
    return prev, acc


def replay(gaps: Sequence[float | None], start: int, window_h: int, lead: int) -> list[int]:
    """The direction held AFTER each hour of `gaps` (oldest first), starting from `start`. An hour's own gap
    counts in the window that ends with it, so out[i] is what the pair holds during hour i + 1."""
    out, d = [], start
    signs = [gap_sign(g) for g in gaps]
    acc = 0
    for i, s in enumerate(signs):
        acc += s
        if i >= window_h:
            acc -= signs[i - window_h]
        if acc > lead:
            d = -1
        elif acc < -lead:
            d = 1
        out.append(d)
    return out


def classify(held: int, gap: float | None) -> str:
    """One market-hour: `flat` (nothing held), `unknown` (no settled gap), `nogap`, `boosted` or `wrong`."""
    if not held:
        return "flat"
    if gap is None:
        return "unknown"
    want = boosted_dir(gap)
    if not want:
        return "nogap"
    return "boosted" if held == want else "wrong"


def score(gaps: Sequence[float | None], dirs: Sequence[int], flip_bps: float = 0.0, usd: float = 1000.0) -> dict:
    """Backtest of one market: `dirs[i]` is held during hour i, whose settled gap is gaps[i]. Hours and USD per
    `usd` a side: carry earned (the held direction earns -dir x gap), and `flip_bps` paid for each change."""
    n = len(gaps)
    res = {"hours": n, "boosted": 0, "wrong": 0, "nogap": 0, "flat": 0, "unknown": 0, "flips": 0,
           "carry_usd": 0.0, "cost_usd": 0.0}
    for i in range(n):
        res[classify(dirs[i], gaps[i])] += 1
        if gaps[i] is not None:
            res["carry_usd"] += -dirs[i] * gaps[i] / 100.0 * usd
        if i and dirs[i] != dirs[i - 1]:
            res["flips"] += 1
            # a turn is a close and an open; a move from or to flat is one of the two
            res["cost_usd"] += flip_bps / 1e4 * usd * (abs(dirs[i] - dirs[i - 1]) / 2.0)
    res["net_usd"] = res["carry_usd"] - res["cost_usd"]
    return res
