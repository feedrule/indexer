"""Hartigan's dip test of unimodality (Hartigan & Hartigan, 1985), in numpy.

The dip of a sample is the largest distance between its empirical distribution function and the
closest unimodal distribution function: near 0 for one hump, larger for two or more. `dip` follows
the original algorithm (the greatest convex minorant and least concave majorant, narrowed until
they meet). `p_value` compares a dip with the dips of uniform samples (the least favourable unimodal
distribution), simulated with a fixed seed. sqrt(n) x dip barely depends on n, so the uniform
samples have one of a few sizes (the power of 2 at or below n), each simulated once.
"""

import math
from functools import cache

import numpy as np
import numpy.typing as npt

NULL_SAMPLES = 200  # uniform samples simulated per sample size for p_value
NULL_SEED = 0
MIN_SIZE = 8  # fewer values say nothing about humps


def dip(values: npt.ArrayLike) -> float:
    """The dip statistic of a sample: between 1/(2n) and 1/4."""
    x = np.sort(np.asarray(values, dtype=np.float64))
    n = len(x)
    if n < 2 or x[0] == x[-1]:
        return 0.0
    mn = _minorant_links(x)
    mj = _majorant_links(x)
    low, high = 0, n - 1
    best = 1.0  # in counts; divided by 2n at the end
    while True:
        gcm = [high]  # the convex minorant's knots, from high down to low
        while gcm[-1] > low:
            gcm.append(int(mn[gcm[-1]]))
        lcm = [low]  # the concave majorant's knots, from low up to high
        while lcm[-1] < high:
            lcm.append(int(mj[lcm[-1]]))
        l_gcm, l_lcm = len(gcm) - 1, len(lcm) - 1
        ig, ih = l_gcm, l_lcm
        d = 0.0
        if l_gcm != 1 or l_lcm != 1:
            ix, iv = l_gcm - 1, 1
            while True:
                gcmix, lcmiv = gcm[ix], lcm[iv]
                if gcmix > lcmiv:
                    g1 = gcm[ix + 1]
                    dx = (lcmiv - g1 + 1) - (x[lcmiv] - x[g1]) * (gcmix - g1) / (x[gcmix] - x[g1])
                    iv += 1
                    if dx >= d:
                        d, ig, ih = dx, ix + 1, iv - 1
                else:
                    l1 = lcm[iv - 1]
                    dx = (x[gcmix] - x[l1]) * (lcmiv - l1) / (x[lcmiv] - x[l1]) - (gcmix - l1 - 1)
                    ix -= 1
                    if dx >= d:
                        d, ig, ih = dx, ix + 1, iv
                ix = max(ix, 0)
                iv = min(iv, l_lcm)
                if gcm[ix] == lcm[iv]:
                    break
        else:
            d = 1.0
        if d < best:
            break
        dip_l = max([_gap(x, gcm[j + 1], gcm[j], lower=True) for j in range(ig, l_gcm)] or [0.0])
        dip_u = max([_gap(x, lcm[j], lcm[j + 1], lower=False) for j in range(ih, l_lcm)] or [0.0])
        best = max(best, dip_l, dip_u)
        if low == gcm[ig] and high == lcm[ih]:
            break
        low, high = gcm[ig], lcm[ih]
    return best / (2 * n)


def p_value(values: npt.ArrayLike) -> float:
    """The share of uniform samples whose sqrt(n) x dip is at least this sample's: small when
    the sample has more than one hump. 1 for fewer than MIN_SIZE values."""
    sample = np.asarray(values, dtype=np.float64)
    n = len(sample)
    if n < MIN_SIZE:
        return 1.0
    size = 1 << (n.bit_length() - 1)
    null = _null_dips(size)
    observed = math.sqrt(n) * dip(sample)
    return float((np.count_nonzero(null >= observed) + 1) / (len(null) + 1))


@cache
def _null_dips(size: int) -> npt.NDArray[np.float64]:
    """sqrt(size) x the dips of NULL_SAMPLES uniform samples of that size."""
    rng = np.random.default_rng(NULL_SEED)
    dips = np.array([dip(rng.random(size)) for _ in range(NULL_SAMPLES)], dtype=np.float64)
    return dips * math.sqrt(size)


def _gap(x: npt.NDArray[np.float64], jb: int, je: int, *, lower: bool) -> float:
    """The largest distance, in counts, between the empirical distribution and the straight
    piece of the minorant (lower) or majorant between the knots jb < je."""
    if je - jb <= 1 or x[je] == x[jb]:
        return 1.0
    jj = np.arange(jb, je + 1)
    line = (x[jj] - x[jb]) * (je - jb) / (x[je] - x[jb])
    t = (jj - jb + 1) - line if lower else line - (jj - jb - 1)
    return max(1.0, float(t.max()))


def _minorant_links(x: npt.NDArray[np.float64]) -> npt.NDArray[np.intp]:
    """For each j, the previous knot of the greatest convex minorant of x[0..j]."""
    n = len(x)
    mn = np.zeros(n, dtype=np.intp)
    for j in range(1, n):
        mn[j] = j - 1
        while True:
            a = int(mn[j])
            b = int(mn[a])
            if a == 0 or (x[j] - x[a]) * (a - b) < (x[a] - x[b]) * (j - a):
                break
            mn[j] = b
    return mn


def _majorant_links(x: npt.NDArray[np.float64]) -> npt.NDArray[np.intp]:
    """For each k, the next knot of the least concave majorant of x[k..n-1]."""
    n = len(x)
    mj = np.full(n, n - 1, dtype=np.intp)
    for k in range(n - 2, -1, -1):
        mj[k] = k + 1
        while True:
            a = int(mj[k])
            b = int(mj[a])
            if a == n - 1 or (x[k] - x[a]) * (a - b) < (x[a] - x[b]) * (k - a):
                break
            mj[k] = b
    return mj
