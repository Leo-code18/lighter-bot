"""Small pure-Python statistics for the order-flow study (the repo's venv has no numpy).

All functions take plain lists. Correlations come with a block-bootstrap confidence interval, because
every sample here is serially dependent (overlapping forward returns, fills that cluster in time): a
naive t-statistic would overstate the evidence by an order of magnitude.
"""
from __future__ import annotations

import math
import random
from bisect import bisect_left


def mean(x):
    return sum(x) / len(x) if x else float("nan")


def stdev(x):
    n = len(x)
    if n < 2:
        return float("nan")
    m = sum(x) / n
    return math.sqrt(sum((v - m) ** 2 for v in x) / (n - 1))


def ranks(x):
    """Average ranks (ties share the mean rank), 1-based."""
    idx = sorted(range(len(x)), key=x.__getitem__)
    r = [0.0] * len(x)
    i = 0
    n = len(x)
    while i < n:
        j = i
        while j + 1 < n and x[idx[j + 1]] == x[idx[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            r[idx[k]] = avg
        i = j + 1
    return r


def pearson(x, y):
    n = len(x)
    if n < 3:
        return float("nan")
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return float("nan")
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    return sxy / math.sqrt(sxx * syy)


def spearman(x, y):
    return pearson(ranks(x), ranks(y))


def _block_stats(x, y, blocks):
    """Per-block sufficient statistics for Pearson: (n, sx, sy, sxx, syy, sxy)."""
    out = {}
    for a, b, k in zip(x, y, blocks):
        s = out.get(k)
        if s is None:
            s = out[k] = [0, 0.0, 0.0, 0.0, 0.0, 0.0]
        s[0] += 1
        s[1] += a
        s[2] += b
        s[3] += a * a
        s[4] += b * b
        s[5] += a * b
    return list(out.values())


def _pearson_from(stats):
    n = sum(s[0] for s in stats)
    if n < 3:
        return float("nan")
    sx = sum(s[1] for s in stats)
    sy = sum(s[2] for s in stats)
    sxx = sum(s[3] for s in stats) - sx * sx / n
    syy = sum(s[4] for s in stats) - sy * sy / n
    sxy = sum(s[5] for s in stats) - sx * sy / n
    if sxx <= 0 or syy <= 0:
        return float("nan")
    return sxy / math.sqrt(sxx * syy)


def ic_with_ci(x, y, blocks, reps=300, seed=7, rank=True):
    """Spearman (rank=True) or Pearson IC with a block-bootstrap 95% CI.

    `blocks` assigns every sample to a block id (e.g. int(t // 120): two-minute blocks); whole blocks are
    resampled with replacement, which keeps the serial dependence inside each block.
    Returns (ic, lo, hi, n, n_blocks).
    """
    n = len(x)
    if n < 10:
        return (float("nan"),) * 3 + (n, 0)
    xx, yy = (ranks(x), ranks(y)) if rank else (x, y)
    st = _block_stats(xx, yy, blocks)
    ic = _pearson_from(st)
    rng = random.Random(seed)
    nb = len(st)
    est = []
    for _ in range(reps):
        samp = [st[rng.randrange(nb)] for _ in range(nb)]
        v = _pearson_from(samp)
        if v == v:
            est.append(v)
    est.sort()
    if len(est) < 20:
        return ic, float("nan"), float("nan"), n, nb
    return ic, est[int(0.025 * len(est))], est[int(0.975 * len(est)) - 1], n, nb


def mean_ci(vals, blocks, reps=300, seed=11):
    """Mean with a block-bootstrap 95% CI. Returns (mean, lo, hi, n, n_blocks)."""
    n = len(vals)
    if n == 0:
        return (float("nan"),) * 3 + (0, 0)
    agg = {}
    for v, k in zip(vals, blocks):
        s = agg.setdefault(k, [0, 0.0])
        s[0] += 1
        s[1] += v
    st = list(agg.values())
    tot = sum(s[1] for s in st) / sum(s[0] for s in st)
    if len(st) < 5:
        return tot, float("nan"), float("nan"), n, len(st)
    rng = random.Random(seed)
    nb = len(st)
    est = []
    for _ in range(reps):
        c = sg = 0
        for _ in range(nb):
            s = st[rng.randrange(nb)]
            c += s[0]
            sg += s[1]
        est.append(sg / c)
    est.sort()
    return tot, est[int(0.025 * reps)], est[int(0.975 * reps) - 1], n, nb


def hit_rate(sig, ret):
    """Share of samples with sign(sig) == sign(ret), over samples where both are non-zero.
    Returns (hit, n_used, share_of_ret_nonzero)."""
    hit = used = nz = 0
    for s, r in zip(sig, ret):
        if r != 0:
            nz += 1
        if s == 0 or r == 0:
            continue
        used += 1
        if (s > 0) == (r > 0):
            hit += 1
    return (hit / used if used else float("nan")), used, (nz / len(ret) if ret else float("nan"))


def quantile(sorted_vals, q):
    if not sorted_vals:
        return float("nan")
    i = min(len(sorted_vals) - 1, max(0, int(q * len(sorted_vals))))
    return sorted_vals[i]


def bucket_means(sig, ret, nb=5):
    """Mean return by signal quantile bucket (equal-count). Returns [(bucket_mean_sig, mean_ret, n)]."""
    idx = sorted(range(len(sig)), key=sig.__getitem__)
    out = []
    n = len(idx)
    for b in range(nb):
        sl = idx[b * n // nb:(b + 1) * n // nb]
        if sl:
            out.append((mean([sig[i] for i in sl]), mean([ret[i] for i in sl]), len(sl)))
    return out


def ols(X, y, ridge=0.0):
    """Ridge least squares via normal equations. X: list of rows (no intercept column is added). Returns coefs."""
    k = len(X[0])
    A = [[0.0] * k for _ in range(k)]
    b = [0.0] * k
    for row, t in zip(X, y):
        for i in range(k):
            ri = row[i]
            b[i] += ri * t
            Ai = A[i]
            for j in range(i, k):
                Ai[j] += ri * row[j]
    for i in range(k):
        for j in range(i):
            A[i][j] = A[j][i]
        A[i][i] += ridge * (A[i][i] if A[i][i] > 0 else 1.0)
    # gaussian elimination
    M = [A[i] + [b[i]] for i in range(k)]
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-12:
            continue
        M[c], M[p] = M[p], M[c]
        for r in range(c + 1, k):
            f = M[r][c] / M[c][c]
            for cc in range(c, k + 1):
                M[r][cc] -= f * M[c][cc]
    x = [0.0] * k
    for i in range(k - 1, -1, -1):
        s = M[i][k] - sum(M[i][j] * x[j] for j in range(i + 1, k))
        x[i] = s / M[i][i] if abs(M[i][i]) > 1e-12 else 0.0
    return x


def nearest_index(sorted_t, t):
    """Index of the last element <= t in a sorted list (or -1)."""
    return bisect_left(sorted_t, t + 1e-12) - 1
