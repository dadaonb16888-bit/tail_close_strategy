"""E02/E03 分组检验：VWAP 形态与「放量/缩量 × 价格方向」的真实面板收益。

纪律：
- 只读取面板里已经按 cutoff 可见的 as-of 因子与次日收益，不使用任何 cutoff 后信息构造分组；
- 分组规则与 `factors.asof_factors.classify_vwap_patterns` 的预登记规则一致，不调阈值；
- 每日先算各组的等权平均收益，再算相对「同日同池全部可交易样本」的超额；统计显著性使用日度序列的
  Newey-West t 与块状 bootstrap 区间，不把逐笔样本当独立观测。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tail_close.analysis.stats import bootstrap_ci, newey_west_t


def _summary_from_daily(daily: pd.DataFrame, group_col: str, value_col: str) -> pd.DataFrame:
    mean_col = f"mean_{value_col}"
    if daily.empty:
        return pd.DataFrame(columns=[group_col, "n_days", mean_col, "nw_t", "ci_lo", "ci_hi"])
    rows = []
    for key, g in daily.groupby(group_col, sort=True):
        s = g[value_col].dropna().astype(float)
        if s.empty:
            continue
        hac = newey_west_t(s)
        ci = bootstrap_ci(s, n_boot=1000, block=5, seed=0) if len(s) >= 2 else {"lo": np.nan, "hi": np.nan}
        rows.append({
            group_col: key, "n_days": int(len(s)), mean_col: float(s.mean()),
            "nw_t": float(hac["t"]), "ci_lo": float(ci["lo"]), "ci_hi": float(ci["hi"]),
        })
    cols = [group_col, "n_days", mean_col, "nw_t", "ci_lo", "ci_hi"]
    return pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)


def pattern_daily_returns(
    panel: pd.DataFrame,
    ret_col: str = "fwd_ret",
    pattern_col: str = "vwap_pattern",
) -> pd.DataFrame:
    """逐日 × 形态的等权平均收益与相对同池的超额收益。"""
    if panel.empty or pattern_col not in panel.columns:
        return pd.DataFrame(columns=["trade_date", pattern_col, "n", "mean_ret", "pool_mean", "excess"])
    use = panel.copy()
    if "tradable" in use.columns:
        use = use[use["tradable"].astype(bool)]
    use = use.dropna(subset=[ret_col, pattern_col])
    if use.empty:
        return pd.DataFrame(columns=["trade_date", pattern_col, "n", "mean_ret", "pool_mean", "excess"])
    rows = []
    for day, g in use.groupby("trade_date", sort=True):
        pool_mean = float(g[ret_col].astype(float).mean())
        for pattern, sub in g.groupby(pattern_col, sort=True):
            r = sub[ret_col].astype(float)
            rows.append({
                "trade_date": day, pattern_col: pattern, "n": int(len(r)),
                "mean_ret": float(r.mean()), "pool_mean": pool_mean,
                "excess": float(r.mean() - pool_mean),
            })
    return pd.DataFrame(rows)


def pattern_summary(panel: pd.DataFrame, ret_col: str = "fwd_ret") -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回（逐日明细，形态汇总）。汇总含：出现天数、平均每日股票数、绝对收益、超额及 NW t。"""
    daily = pattern_daily_returns(panel, ret_col=ret_col)
    cols = ["vwap_pattern", "n_days", "avg_n", "mean_ret", "mean_excess", "nw_t_ret", "nw_t_excess", "ci_lo", "ci_hi"]
    if daily.empty:
        return daily, pd.DataFrame(columns=cols)
    excess = _summary_from_daily(daily, "vwap_pattern", "excess")
    ret = _summary_from_daily(daily, "vwap_pattern", "mean_ret")
    base = daily.groupby("vwap_pattern").agg(n_days=("n", "size"), avg_n=("n", "mean")).reset_index()
    out = base.merge(
        ret[["vwap_pattern", "mean_mean_ret", "nw_t"]].rename(columns={"mean_mean_ret": "mean_ret", "nw_t": "nw_t_ret"}),
        on="vwap_pattern", how="left",
    ).merge(
        excess[["vwap_pattern", "mean_excess", "nw_t", "ci_lo", "ci_hi"]].rename(columns={"nw_t": "nw_t_excess"}),
        on="vwap_pattern", how="left",
    )
    return daily, out[cols].sort_values("mean_excess", ascending=False).reset_index(drop=True)


def volume_price_daily_returns(
    panel: pd.DataFrame,
    ret_col: str = "fwd_ret",
    accel_col: str = "amount_accel_5_20",
    ret_factor_col: str = "ret_20_fixed",
) -> pd.DataFrame:
    """逐日 × 四象限（放量/缩量 × 上涨/下跌）的等权收益与同池超额。

    放量/缩量以当日横截面 `amount_accel_5_20` 中位数为界；价格方向用当日 `ret_20_fixed` 正负。
    分组只用截至 cutoff 的字段，先分组再读 `ret_col` 标签，避免未来信息进入分组。
    """
    cols = ["trade_date", "cell", "n", "mean_ret", "pool_mean", "excess"]
    if panel.empty or not {accel_col, ret_factor_col}.issubset(panel.columns):
        return pd.DataFrame(columns=cols)
    use = panel.copy()
    if "tradable" in use.columns:
        use = use[use["tradable"].astype(bool)]
    use = use.dropna(subset=[ret_col, accel_col, ret_factor_col])
    if use.empty:
        return pd.DataFrame(columns=cols)
    rows = []
    for day, g in use.groupby("trade_date", sort=True):
        accel = pd.to_numeric(g[accel_col], errors="coerce")
        med = accel.median()
        vol_state = np.where(accel > med, "放量", "缩量")
        px_state = np.where(pd.to_numeric(g[ret_factor_col], errors="coerce") > 0, "上涨", "下跌")
        cell = pd.Series(vol_state, index=g.index) + pd.Series(px_state, index=g.index)
        pool_mean = float(g[ret_col].astype(float).mean())
        for name, sub in g.groupby(cell, sort=True):
            r = sub[ret_col].astype(float)
            rows.append({
                "trade_date": day, "cell": name, "n": int(len(r)),
                "mean_ret": float(r.mean()), "pool_mean": pool_mean,
                "excess": float(r.mean() - pool_mean),
            })
    return pd.DataFrame(rows, columns=cols)


def volume_price_summary(panel: pd.DataFrame, ret_col: str = "fwd_ret") -> tuple[pd.DataFrame, pd.DataFrame]:
    daily = volume_price_daily_returns(panel, ret_col=ret_col)
    cols = ["cell", "n_days", "avg_n", "mean_ret", "mean_excess", "nw_t_excess", "ci_lo", "ci_hi"]
    if daily.empty:
        return daily, pd.DataFrame(columns=cols)
    excess = _summary_from_daily(daily, "cell", "excess")
    ret = _summary_from_daily(daily, "cell", "mean_ret")
    base = daily.groupby("cell").agg(n_days=("n", "size"), avg_n=("n", "mean")).reset_index()
    out = base.merge(
        ret[["cell", "mean_mean_ret", "nw_t"]].rename(columns={"mean_mean_ret": "mean_ret", "nw_t": "nw_t_ret"}),
        on="cell", how="left",
    ).merge(
        excess[["cell", "mean_excess", "nw_t", "ci_lo", "ci_hi"]].rename(columns={"nw_t": "nw_t_excess"}),
        on="cell", how="left",
    )
    return daily, out[cols].sort_values("cell").reset_index(drop=True)
