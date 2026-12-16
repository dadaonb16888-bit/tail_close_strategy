"""Phase 2：因子检验模块（IC / 分层 / 相关性），全部为横截面逐日检验。

规则：
- IC 用 Spearman 秩相关（对极端值稳健）；
- 每个交易日独立算一个 IC，再对时间序列做统计（t = mean / std * sqrt(n)）；
- 分层收益按当日因子排序等分 n 层，取各层次日收益均值；
- 本模块只产出"因子有没有信息"的证据，不产出交易指令。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def daily_ic(factors: pd.DataFrame, forward_ret: pd.Series, method: str = "spearman") -> pd.Series:
    """单日横截面 IC：每个因子与次日收益的秩相关。

    注：pandas 3 的 corr(method="spearman") 需要 scipy，这里用「先取秩再算 Pearson」自实现，不依赖 scipy。
    """
    out = {}
    for col in factors.columns:
        s = factors[col]
        m = s.notna() & forward_ret.notna()
        if m.sum() < 5:
            out[col] = np.nan
        elif method == "spearman":
            out[col] = s[m].rank(method="average").corr(forward_ret[m].rank(method="average"), method="pearson")
        else:
            out[col] = s[m].corr(forward_ret[m], method=method)
    return pd.Series(out)


def ic_summary(ic_df: pd.DataFrame) -> pd.DataFrame:
    """把逐日 IC 汇总为因子级指标。

    ic_df: index=trade_date, columns=factor
    返回：index=factor，列：n_days, ic_mean, ic_std, ic_ir, ic_t, ic_pos_ratio
    """
    rows = {}
    for col in ic_df.columns:
        s = ic_df[col].dropna()
        n = int(len(s))
        if n == 0:
            rows[col] = {"n_days": 0, "ic_mean": np.nan, "ic_std": np.nan, "ic_ir": np.nan, "ic_t": np.nan, "ic_pos_ratio": np.nan}
            continue
        mean = float(s.mean())
        std = float(s.std(ddof=1)) if n > 1 else np.nan
        ir = mean / std if std and std > 0 else np.nan
        t = ir * np.sqrt(n) if pd.notna(ir) else np.nan
        rows[col] = {
            "n_days": n,
            "ic_mean": mean,
            "ic_std": std,
            "ic_ir": ir,
            "ic_t": float(t) if pd.notna(t) else np.nan,
            "ic_pos_ratio": float((s > 0).mean()),
        }
    return pd.DataFrame.from_dict(rows, orient="index")


def quantile_returns(
    factors: pd.DataFrame,
    forward_ret: pd.Series,
    n_quantiles: int = 5,
) -> pd.DataFrame:
    """单日分层收益：按因子把股票等分 n 层，返回每层平均次日收益。"""
    out = {}
    for col in factors.columns:
        s = factors[col]
        m = s.notna() & forward_ret.notna()
        if m.sum() < n_quantiles:
            out[col] = pd.Series(np.nan, index=range(1, n_quantiles + 1))
            continue
        q = pd.qcut(s[m].rank(method="first"), n_quantiles, labels=False) + 1
        out[col] = forward_ret[m].groupby(q).mean()
        out[col].index = range(1, n_quantiles + 1)
    return pd.DataFrame(out)


def factor_correlation(factors: pd.DataFrame, method: str = "spearman") -> pd.DataFrame:
    """因子间横截面秩相关（全样本 pooled）。同样不依赖 scipy。"""
    if method == "spearman":
        return factors.rank(method="average").corr(method="pearson")
    return factors.corr(method=method)


def shift_direction(ic_summary_df: pd.DataFrame) -> pd.DataFrame:
    """给每个因子标一个方向建议：ic_mean>0 为 +1，<0 为 -1（只作记录，不改数据）。"""
    out = ic_summary_df.copy()
    out["direction"] = np.where(out["ic_mean"] >= 0, 1, -1)
    return out