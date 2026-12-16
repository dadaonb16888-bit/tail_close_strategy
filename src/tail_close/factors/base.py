"""因子预处理：去极值、标准化、中性化。

所有函数都是**横截面**（单日）操作，纯函数，不修改入参。
纪律：
- 标准化只在当日可交易的股票池内做，不得用全样本参数（未来函数）；
- 中性化只允许用当日可知的信息（板块、流通市值），不得用历史统计量。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def winsorize(s: pd.Series, lower: float = 0.01, upper: float = 0.99) -> pd.Series:
    """按分位数缩尾（MAD 之外最常用的一种）。"""
    x = pd.to_numeric(s, errors="coerce")
    if x.notna().sum() < 3:
        return x
    lo, hi = x.quantile(lower), x.quantile(upper)
    return x.clip(lower=lo, upper=hi)


def zscore(s: pd.Series) -> pd.Series:
    """横截面 z-score，NaN 保留。"""
    x = pd.to_numeric(s, errors="coerce")
    mu, sigma = x.mean(), x.std(ddof=0)
    if not np.isfinite(sigma) or sigma == 0:
        return x * np.nan
    return (x - mu) / sigma


def rank_pct(s: pd.Series) -> pd.Series:
    """横截面百分位排名（0~1），对极端值最稳健。"""
    return pd.to_numeric(s, errors="coerce").rank(pct=True)


def neutral_style(
    df: pd.DataFrame,
    factor: str,
    board_col: str = "board",
    size_col: str | None = "float_mv",
    n_size_buckets: int = 5,
) -> pd.Series:
    """对因子做 板块 + 市值分层 去均值（行业缺失时的替代方案）。

    步骤：
      1. 按 board_col 分组；
      2. 若 size_col 存在且非空，在板块内按流通市值再分 n_size_buckets 档；
      3. 每个格子里减去该格均值。
    返回与 df 对齐的 Series。
    """
    y = pd.to_numeric(df[factor], errors="coerce")
    valid = y.notna()
    out = pd.Series(np.nan, index=df.index, dtype="float64")

    if valid.sum() == 0:
        return out

    work = df.loc[valid, [board_col]].copy()
    work["y"] = y[valid]
    groups = [board_col]
    if size_col is not None and size_col in df.columns:
        work["size_bucket"] = (
            df.loc[valid].groupby(board_col)[size_col]
            .transform(lambda v: pd.qcut(v.rank(method="first"), n_size_buckets, labels=False, duplicates="drop"))
            .fillna(-1)
        )
        groups = [board_col, "size_bucket"]

    demeaned = work["y"] - work.groupby(groups)["y"].transform("mean")
    out.loc[valid] = demeaned
    return out


def prepare_factor(
    df: pd.DataFrame,
    factor: str,
    board_col: str = "board",
    size_col: str | None = "float_mv",
    do_winsorize: bool = True,
    do_neutral: bool = True,
) -> pd.Series:
    """标准流水线：缩尾 → 市值/板块中性 → z-score。"""
    x = pd.to_numeric(df[factor], errors="coerce")
    if do_winsorize:
        x = winsorize(x)
    if do_neutral:
        tmp = df[[board_col]].copy()
        tmp["_v"] = x
        if size_col and size_col in df.columns:
            tmp[size_col] = df[size_col]
        x = neutral_style(tmp, "_v", board_col=board_col, size_col=size_col if size_col in df.columns else None)
    return zscore(x)