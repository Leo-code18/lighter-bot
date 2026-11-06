"""Fraction of unattended windows (laptop asleep, no deleverage/rebalance) in which price moves far enough,
either way, to reach a leg's liquidation distance. Binance 1h candles (research/data/candles/binance/1h)."""
import csv, sys, datetime as dt
ROOT = "C:/Users/JensonRadjawali/Downloads/lighter-bot/research/data/candles/binance/1h/"
WIN = [40, 12]
THR = [0.052, 0.12, 0.15, 0.29]
for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
    rows = []
    with open(ROOT + sym + ".csv") as f:
        r = csv.reader(f); next(r)
        for t, o, h, l, c, *_ in r:
            rows.append((int(t), float(o), float(h), float(l)))
    for since in ("2022-01-01", "2024-10-27"):
        t0 = dt.datetime.fromisoformat(since).replace(tzinfo=dt.timezone.utc).timestamp() * 1000
        rr = [x for x in rows if x[0] >= t0]
        for w in WIN:
            n = 0; hits = {k: 0 for k in THR}; worst = 0
            for i in range(0, len(rr) - w, 1):
                o = rr[i][1]
                hi = max(x[2] for x in rr[i:i + w]); lo = min(x[3] for x in rr[i:i + w])
                exc = max(hi / o - 1, 1 - lo / o)
                worst = max(worst, exc); n += 1
                for k in THR:
                    if exc >= k: hits[k] += 1
            print(sym, "since", since, f"{w}h windows n={n}", " ".join(f">={k*100:.1f}%:{hits[k]/n*100:.2f}%" for k in THR), f"worst {worst*100:.1f}%")
