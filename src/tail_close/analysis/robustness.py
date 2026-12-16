"""Phase 4 稳健性辅助：分年稳定性、成本敏感性、TopN 敏感性。"""
from __future__ import annotations

import numpy as np
import pandas as pd


def by_year(ic_df: pd.DataFrame) -> pd.DataFrame:
    """把逐日 IC 按年份聚合：returns index=year, columns=factor 的 IC 均值。"""
    if ic_df.empty:
        return pd.DataFrame()
    years = pd.Index(ic_df.index.astype(str).str[:4], name="year")
    return ic_df.groupby(years).mean()


def ic_direction_consistency(ic_df: pd.DataFrame) -> pd.Series:
    """各年份 IC 均值方向与全样本一致的比例（1.0 = 年年同向）。"""
    yearly = by_year(ic_df)
    overall = ic_df.mean()
    if yearly.empty:
        return pd.Series(dtype=float)
    same = np.sign(yearly).eq(np.sign(overall).reindex(yearly.columns), axis=1)
    return same.mean()


def cost_scenario(trades: pd.DataFrame, multipliers=(0.0, 1.0, 2.0, 3.0)) -> pd.DataFrame:
    """成本敏感性：把每笔的 (gross − net) 视作成本，按倍数 m 重算净收益。

    返回 index=multiplier，列：mean_net, win_rate, n。
    """
    if trades.empty:
        return pd.DataFrame()
    f = trades[trades["status"] == "FILLED"].dropna(subset=["gross_return", "net_return"]).copy()
    if f.empty:
        return pd.DataFrame()
    cost = f["gross_return"] - f["net_return"]
    rows = {}
    for m in multipliers:
        r = f["gross_return"] - m * cost
        rows[float(m)] = {"mean_net": float(r.mean()), "win_rate": float((r > 0).mean()), "n": int(len(r))}
    return pd.DataFrame.from_dict(rows, orient="index")