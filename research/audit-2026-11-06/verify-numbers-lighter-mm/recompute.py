"""Independent streaming recompute of the LIT/USDC spot paper runs (read-only)."""
import json, sys, glob, os, math, random, statistics
from datetime import datetime, timezone

ROOT = "C:/Users/JensonRadjawali/Downloads/lighter-bot/logs"
SPLIT = 1793167175.0   # 28 Oct 13:59:35 SGT = 05:59:35 UTC


def utcday(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%m-%d")


def run(folder, eng, blocks_min=20):
    files = sorted(glob.glob(f"{ROOT}/{folder}/{eng}-*.jsonl"))
    stamps = []
    st = []          # (t, pnl_net, realized, fees, inv, halted, day_pnl)
    nf = nmk = nioc = 0
    fee_m = fee_t = vol = vol_ioc = 0.0
    px = []
    first_px = last_px = None
    vetoes = None
    for fn in files:
        with open(fn, encoding="utf-8") as fh:
            for line in fh:
                if '"kind": "status"' in line or '"kind": "stop"' in line or '"kind": "start"' in line:
                    e = json.loads(line)
                    stamps.append(e["t"])
                    if "pnl_net" in e:
                        inv = sum((e.get("inv_usd") or {}).values())
                        st.append((e["t"], e["pnl_net"], e.get("realized"), e.get("fees"), inv,
                                   e.get("halted"), e.get("day_pnl")))
                        vetoes = e.get("vetoes")
                elif '"kind": "fill"' in line:
                    e = json.loads(line)
                    nf += 1
                    vol += e["usd"]
                    if e.get("maker", True):
                        nmk += 1
                        fee_m += e.get("fee") or 0
                    else:
                        nioc += 1
                        fee_t += e.get("fee") or 0
                        vol_ioc += e["usd"]
                    p = e["px"]
                    if first_px is None:
                        first_px = p
                    last_px = p
                    px.append(p)
    stamps.sort()
    st.sort()
    active = 0.0
    gaps = []
    for a, b in zip(stamps, stamps[1:]):
        if b - a <= 120:
            active += b - a
        else:
            gaps.append((a, b))
    H = active / 3600
    out = {"eng": eng, "folder": folder, "files": len(files), "status_n": len(st), "active_h": round(H, 3),
           "wall_h": round((stamps[-1] - stamps[0]) / 3600, 2), "t0": stamps[0], "t1": stamps[-1],
           "gaps_n": len(gaps), "gaps_h": [round((b - a) / 3600, 2) for a, b in gaps if b - a > 600]}
    last = st[-1]
    out.update(pnl_net=last[1], realized=last[2], fees=last[3], inv_last=last[4], per_day=last[1] / H * 24,
               fills=nf, maker=nmk, ioc=nioc, fee_maker=round(fee_m, 3), fee_taker=round(fee_t, 3),
               vol=round(vol, 1), vol_ioc=round(vol_ioc, 1), vetoes=vetoes,
               px_first=first_px, px_last=last_px, px_min=min(px) if px else None, px_max=max(px) if px else None)
    # gap jumps: pnl change across gaps
    gj = []
    idx = 0
    for a, b in gaps:
        pa = [s for s in st if s[0] <= a]
        pb = [s for s in st if s[0] >= b]
        if pa and pb:
            gj.append((round((b - a) / 3600, 2), round(pb[0][1] - pa[-1][1], 3)))
    out["gap_jumps"] = gj
    out["gap_jump_sum"] = round(sum(j for _, j in gj), 3)
    # max drawdown
    peak = mdd = 0.0
    for s in st:
        peak = max(peak, s[1])
        mdd = max(mdd, peak - s[1])
    out["mdd"] = round(mdd, 3)
    # active seconds per status interval and per-day attribution
    act_day = {}
    pnl_day = {}
    prev = None
    for s in st:
        d = utcday(s[0])
        if prev is not None:
            dt = s[0] - prev[0]
            if dt <= 120:
                act_day[d] = act_day.get(d, 0) + dt
            pnl_day[d] = pnl_day.get(d, 0) + (s[1] - prev[1])
        else:
            pnl_day[d] = pnl_day.get(d, 0) + s[1]
        prev = s
    out["days"] = {d: (round(act_day.get(d, 0) / 3600, 2), round(pnl_day[d], 2),
                       round(pnl_day[d] / max(act_day.get(d, 0), 1) * 86400, 2)) for d in sorted(pnl_day)}
    # pre/post split
    pre = [s for s in st if s[0] <= SPLIT]
    p_split = pre[-1][1] if pre else 0.0
    act_post = 0.0
    prev = None
    for s in st:
        if prev is not None and s[0] > SPLIT and s[0] - prev[0] <= 120:
            act_post += s[0] - prev[0]
        prev = s
    out["pnl_at_split"] = round(p_split, 3)
    out["post_pnl"] = round(last[1] - p_split, 3)
    out["post_active_h"] = round(act_post / 3600, 2)
    out["post_per_day"] = round((last[1] - p_split) / max(act_post, 1) * 86400, 3)
    # halves by active time
    cum = 0.0
    prev = None
    half_pnl = None
    for s in st:
        if prev is not None and s[0] - prev[0] <= 120:
            cum += s[0] - prev[0]
        if half_pnl is None and cum >= active / 2:
            half_pnl = s[1]
        prev = s
    out["half1_per_day"] = round(half_pnl / (H / 2) * 24, 2)
    out["half2_per_day"] = round((last[1] - half_pnl) / (H / 2) * 24, 2)
    # 20-min active blocks after SPLIT (exclude intervals crossing gaps)
    blocks = []
    acc_t = acc_p = 0.0
    prev = None
    for s in st:
        if prev is not None and s[0] > SPLIT and prev[0] >= SPLIT:
            dt = s[0] - prev[0]
            if dt <= 120:
                acc_t += dt
                acc_p += s[1] - prev[1]
                if acc_t >= blocks_min * 60:
                    blocks.append(acc_p / acc_t * 86400)
                    acc_t = acc_p = 0.0
        prev = s
    out["post_blocks_n"] = len(blocks)
    if blocks:
        m = statistics.fmean(blocks)
        sd = statistics.pstdev(blocks)
        out["post_block_mean"] = round(m, 3)
        out["post_block_iid_ci"] = (round(m - 1.96 * sd / math.sqrt(len(blocks)), 2),
                                    round(m + 1.96 * sd / math.sqrt(len(blocks)), 2))
        # moving block bootstrap with 6-block (2 h) blocks, several seeds
        L = 6
        nb = len(blocks) // L
        res = []
        for seed in range(5):
            rnd = random.Random(seed)
            ms = []
            for _ in range(2000):
                xs = []
                for _ in range(nb):
                    i = rnd.randrange(0, len(blocks) - L + 1)
                    xs.extend(blocks[i:i + L])
                ms.append(statistics.fmean(xs))
            ms.sort()
            res.append((round(ms[50], 2), round(ms[1949], 2)))
        out["post_mbb_2h_ci_by_seed"] = res
        L = 36   # 12 h blocks
        nb = max(1, len(blocks) // L)
        res = []
        for seed in range(5):
            rnd = random.Random(seed)
            ms = []
            for _ in range(2000):
                xs = []
                for _ in range(nb):
                    i = rnd.randrange(0, len(blocks) - L + 1)
                    xs.extend(blocks[i:i + L])
                ms.append(statistics.fmean(xs))
            ms.sort()
            res.append((round(ms[50], 2), round(ms[1949], 2)))
        out["post_mbb_12h_ci_by_seed"] = res
    # halted statuses + daily min day_pnl
    hal = {}
    dmin = {}
    for s in st:
        d = utcday(s[0])
        if s[5]:
            hal[d] = hal.get(d, 0) + 1
        if s[6] is not None:
            dmin[d] = min(dmin.get(d, 0), s[6])
    out["halted_status_by_day"] = hal
    out["min_day_pnl_by_day"] = {d: round(v, 2) for d, v in sorted(dmin.items())}
    return out


if __name__ == "__main__":
    folder = sys.argv[1]
    for eng in sys.argv[2:]:
        r = run(folder, eng)
        print(json.dumps(r, default=str))
        sys.stdout.flush()
