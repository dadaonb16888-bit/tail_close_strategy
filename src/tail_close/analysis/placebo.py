"""Phase 4：安慰剂（随机选股）检验。

思路：真实信号每天选 top_n 只。若在同样的可交易池里**每天随机选同样数量**的股票，
其平均 fwd_ret 的分布即"无信息基准"。真实信号的平均收益相对该分布的位置给出经验 p 值。
注意：这不是回测收益（未扣成本、不含涨跌停约束），只用于回答"信号是否比随机强"。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tail_close.analysis.stats import empirical_p


def actual_daily_returns(
    panel: pd.DataFrame,
    selected_map: dict[str, list[str]],
    ret_col: str = "fwd_ret",
    date_col: str = "trade_date",
    id_col: str = "security_id",
) -> pd.Series:
    """给定每日选中的 security_id 列表，返回逐日等权平均 fwd_ret。"""
    rows = {}
    for day, ids in selected_map.items():
        g = panel[(panel[date_col].astype(str) == str(day)) & (panel[id_col].isin(ids))]
        if len(g):
            rows[day] = float(g[ret_col].mean())
    return pd.Series(rows, dtype="float64").sort_index()


def placebo_draws(
    panel: pd.DataFrame,
    n_selected: int,
    n_draws: int = 1000,
    seed: int = 0,
    ret_col: str = "fwd_ret",
    date_col: str = "trade_date",
    tradable_col: str = "tradable",
) -> np.ndarray:
    """随机选股基准：返回 n_draws 个「逐日均值收益的平均值」。"""
    df = panel
    if tradable_col in df.columns:
        df = df[df[tradable_col].astype(bool)]
    # 先冻结当日候选股票池并随机抽样，再读取收益标签；
    # 未来收益缺失不影响抽样名单与样本数量（不补选其他股票）。
    days = []
    for _, g in df.groupby(date_col, sort=True):
        ids = g.index.to_numpy()
        rets = pd.to_numeric(g[ret_col], errors="coerce").to_numpy(dtype=float)
        if len(ids):
            days.append((ids, rets))
    if not days:
        return np.array([])
    rng = np.random.default_rng(seed)
    draws = np.empty(n_draws)
    for b in range(n_draws):
        daily_means = []
        for ids, rets in days:
            k = min(n_selected, len(ids))
            if k == 0:
                continue
            pos = rng.choice(len(ids), size=k, replace=False)
            vals = rets[pos]
            vals = vals[np.isfinite(vals)]
            if len(vals):
                daily_means.append(float(vals.mean()))
        draws[b] = float(np.mean(daily_means)) if daily_means else float("nan")
    return draws


def placebo_test(
    panel: pd.DataFrame,
    selected_map: dict[str, list[str]],
    n_draws: int = 1000,
    seed: int = 0,
    ret_col: str = "fwd_ret",
    date_col: str = "trade_date",
    id_col: str = "security_id",
) -> dict:
    """完整安慰剂检验：真实信号日均收益 vs 随机选股分布。"""
    actual = actual_daily_returns(panel, selected_map, ret_col=ret_col, date_col=date_col, id_col=id_col)
    if actual.empty:
        return {"actual_mean": float("nan"), "null_mean": float("nan"), "p_value": float("nan"), "n_days": 0}
    n_sel = int(round(np.mean([len(v) for v in selected_map.values()]))) or 1
    draws = placebo_draws(panel, n_sel, n_draws=n_draws, seed=seed, ret_col=ret_col, date_col=date_col)
    return {
        "actual_mean": float(actual.mean()),
        "null_mean": float(np.nanmean(draws)) if len(draws) else float("nan"),
        "null_std": float(np.nanstd(draws)) if len(draws) else float("nan"),
        "p_value": empirical_p(float(actual.mean()), draws),
        "n_days": int(len(actual)),
        "n_selected_avg": n_sel,
    }