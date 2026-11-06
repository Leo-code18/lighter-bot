import json, glob, sys
ROOT = "C:/Users/JensonRadjawali/Downloads/lighter-bot/logs/paper-mainnet-litspot12dlat"
for eng in sys.argv[1:]:
    st = []
    for fn in sorted(glob.glob(f"{ROOT}/{eng}-*.jsonl")):
        with open(fn, encoding="utf-8") as fh:
            for line in fh:
                if '"kind": "status"' in line:
                    e = json.loads(line)
                    if "pnl_net" in e:
                        st.append((e["t"], e["pnl_net"], e.get("guards")))
    st.sort()
    sp = []
    for i in range(1, len(st) - 1):
        a, b, c = st[i - 1][1], st[i][1], st[i + 1][1]
        if abs(b - a) > 2.0 and abs(c - a) < 0.5 * abs(b - a):
            sp.append((st[i][0], round(a, 2), round(b, 2), round(c, 2), st[i][2]))
    # where is the max drawdown
    peak = mdd = 0.0; pk_t = tr_t = None; cur_pk_t = None
    for t, p, _ in st:
        if p > peak:
            peak, cur_pk_t = p, t
        if peak - p > mdd:
            mdd, pk_t, tr_t = peak - p, cur_pk_t, t
    # robust mdd: median of 5
    import statistics
    sm = [statistics.median([x[1] for x in st[max(0, i - 2):i + 3]]) for i in range(len(st))]
    peak = mdd2 = 0.0
    for p in sm:
        peak = max(peak, p); mdd2 = max(mdd2, peak - p)
    print(json.dumps({"eng": eng, "n": len(st), "spikes": sp[:15], "n_spikes": len(sp), "mdd": round(mdd, 3),
                      "mdd_peak_t": pk_t, "mdd_trough_t": tr_t, "mdd_median5": round(mdd2, 3)}))
