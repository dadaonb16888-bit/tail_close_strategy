"""Phase 2/3 统计检验工具：块状 bootstrap、Welch t、Newey-West t。

不依赖 scipy。返回的都是字典/元组，方便直接写进报告表。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def bootstrap_ci(
    values,
    n_boot: int = 2000,
    block: int = 1,
    alpha: float = 0.05,
    seed: int = 0,
) -> dict:
    """均值置信区间：block>1 时做 looped（循环）块状 bootstrap，保留序列相关性。"""
    x = np.asarray(values, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    if n == 0:
        return {"mean": float("nan"), "lo": float("nan"), "hi": float("nan"), "n": 0}
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot)
    if block <= 1:
        for b in range(n_boot):
            means[b] = x[rng.integers(0, n, n)].mean()
    else:
        n_blocks = int(np.ceil(n / block))
        for b in range(n_boot):
            starts = rng.integers(0, n, n_blocks)
            idx = (starts[:, None] + np.arange(block)).reshape(-1)[:n] % n
            means[b] = x[idx].mean()
    lo, hi = np.percentile(means, [alpha / 2 * 100, (1 - alpha / 2) * 100])
    return {"mean": float(x.mean()), "lo": float(lo), "hi": float(hi), "n": n}


def welch_t(a, b) -> dict:
    """两独立样本 Welch t 检验。返回 t 与自由度（不返回 p，避免依赖 scipy）。"""
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    a = a[~np.isnan(a)]
    b = b[~np.isnan(b)]
    if len(a) < 2 or len(b) < 2:
        return {"t": float("nan"), "df": float("nan"), "mean_a": float("nan"), "mean_b": float("nan")}
    va, vb = a.var(ddof=1), b.var(ddof=1)
    na, nb = len(a), len(b)
    se2 = va / na + vb / nb
    if se2 == 0:
        return {"t": float("nan"), "df": float("nan"), "mean_a": float(a.mean()), "mean_b": float(b.mean())}
    t = (a.mean() - b.mean()) / np.sqrt(se2)
    df = se2**2 / ((va / na) ** 2 / (na - 1) + (vb / nb) ** 2 / (nb - 1))
    return {"t": float(t), "df": float(df), "mean_a": float(a.mean()), "mean_b": float(b.mean())}


def newey_west_t(values, lag: int | None = None) -> dict:
    """均值的 Newey-West 调整 t 统计量（对序列相关/异方差稳健）。"""
    x = np.asarray(values, dtype=float)
    x = x[~np.isnan(x)]
    n = len(x)
    if n < 3:
        return {"t": float("nan"), "mean": float(x.mean()) if n else float("nan"), "se": float("nan"), "lag": 0}
    if lag is None:
        lag = int(np.floor(4 * (n / 100) ** (2 / 9)))
    e = x - x.mean()
    gamma0 = float(np.dot(e, e) / n)
    var = gamma0
    for j in range(1, lag + 1):
        gj = float(np.dot(e[j:], e[:-j]) / n)
        var += 2 * (1 - j / (lag + 1)) * gj
    if var <= 0:
        return {"t": float("nan"), "mean": float(x.mean()), "se": float("nan"), "lag": lag}
    se = float(np.sqrt(var / n))
    return {"t": float(x.mean() / se), "mean": float(x.mean()), "se": se, "lag": lag}


def p_from_t(t: float, df: float | None = None) -> float:
    """双侧 p 值：用正态分布近似（大样本），不依赖 scipy。df 仅作记录。"""
    if t is None or np.isnan(t):
        return float("nan")
    from math import erfc, sqrt

    return float(erfc(abs(t) / sqrt(2)))


def benjamini_hochberg(p_values: dict | pd.Series, alpha: float = 0.05) -> pd.DataFrame:
    """Benjamini-Hochberg FDR 校正。返回 DataFrame：p, rank, q, reject。"""
    s = pd.Series(p_values, dtype="float64").dropna()
    n = len(s)
    if n == 0:
        return pd.DataFrame(columns=["p", "rank", "q", "reject"])
    order = s.sort_values()
    ranks = np.arange(1, n + 1)
    q = (order.values * n / ranks)
    q = np.minimum.accumulate(q[::-1])[::-1]
    q = np.clip(q, 0, 1)
    out = pd.DataFrame({"p": order.values, "rank": ranks, "q": q, "reject": q <= alpha}, index=order.index)
    return out.sort_values("rank")


def empirical_p(actual: float, null_dist) -> float:
    """置换检验 p 值：P(null >= actual)（单侧）。"""
    x = np.asarray(null_dist, dtype=float)
    x = x[~np.isnan(x)]
    if len(x) == 0:
        return float("nan")
    return float((1 + (x >= actual).sum()) / (1 + len(x)))