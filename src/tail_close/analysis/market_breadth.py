"""E04 可得的市场环境代理：等权市场广度与离散度（按交易日横截面）。

限制：
- 这是「当日可交易池等权代理」，不是沪深300/中证1000官方指数；
- 历史行业映射缺失，行业相对强度/行业广度登记 BLOCKED，不使用当前行业回填。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

MARKET_COLUMNS = [
    "mkt_ret_mean",
    "mkt_ret_median",
    "mkt_breadth_up",
    "mkt_above_vwap_share",
    "mkt_dispersion",
    "mkt_mom20_mean",
]


def market_breadth_snapshot(
    factors: pd.DataFrame,
    tradable: pd.Series | None = None,
) -> dict:
    """单日等权市场广度；factors 为 as-of 因子表，index=security_id。"""
    df = factors
    if tradable is not None:
        df = df[tradable.reindex(df.index).fillna(False).astype(bool)]
    if df.empty:
        return {k: np.nan for k in MARKET_COLUMNS}
    ret = pd.to_numeric(df.get("preclose_to_cutoff_ret"), errors="coerce").dropna()
    above = pd.to_numeric(df.get("close_vs_vwap_full"), errors="coerce").dropna()
    mom20 = pd.to_numeric(df.get("ret_20_fixed"), errors="coerce").dropna()
    return {
        "mkt_ret_mean": float(ret.mean()) if len(ret) else np.nan,
        "mkt_ret_median": float(ret.median()) if len(ret) else np.nan,
        "mkt_breadth_up": float((ret > 0).mean()) if len(ret) else np.nan,
        "mkt_above_vwap_share": float((above > 0).mean()) if len(above) else np.nan,
        "mkt_dispersion": float(ret.std(ddof=1)) if len(ret) > 1 else np.nan,
        "mkt_mom20_mean": float(mom20.mean()) if len(mom20) else np.nan,
    }


def attach_market_breadth(panel: pd.DataFrame) -> pd.DataFrame:
    """给长表面板逐日追加等权市场广度列（只用于研究分层，不参与现有 S/R 信号）。"""
    out = panel.copy()
    if "trade_date" not in out.columns:
        raise KeyError("panel 需要 trade_date 列")
    rows = {}
    for d, g in out.groupby("trade_date", sort=True):
        sub = g.set_index("security_id")
        trad = sub["tradable"] if "tradable" in sub.columns else None
        rows[d] = market_breadth_snapshot(sub, trad)
    meta = pd.DataFrame.from_dict(rows, orient="index")
    for c in MARKET_COLUMNS:
        out[c] = out["trade_date"].map(meta[c]) if c in meta.columns else np.nan
    return out