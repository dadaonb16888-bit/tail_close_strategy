"""E04 可得的市场环境代理：等权市场广度与离散度（按交易日横截面）。

限制：
- 这是「当日可交易池等权代理」，不是沪深300/中证1000官方指数；
- 历史行业映射缺失，行业相对强度/行业广度登记 BLOCKED，不使用当前行业回填。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tail_close.analysis.stats import bootstrap_ci, newey_west_t

BREADTH_STATE_INDICATORS = [
    "mkt_breadth_up",
    "mkt_above_vwap_share",
    "mkt_mom20_mean",
]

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


def daily_market_table(panel: pd.DataFrame, ret_col: str = "fwd_ret") -> pd.DataFrame:
    """逐日市场广度表：每个交易日一行（tradable 过滤后），附当日等权 fwd_ret。"""
    if "trade_date" not in panel.columns:
        raise KeyError("panel 需要 trade_date 列")
    use = panel
    if "tradable" in use.columns:
        use = use[use["tradable"].astype(bool)]
    rows = []
    for day, g in use.groupby("trade_date", sort=True):
        sub = g.set_index("security_id")
        trad = sub["tradable"] if "tradable" in sub.columns else None
        row = {"trade_date": day, "n_tradable": int(len(g))}
        if all(c in g.columns for c in MARKET_COLUMNS):
            # 已附广度列时每只股票值相同，取首行即可
            for c in MARKET_COLUMNS:
                row[c] = float(g[c].iloc[0]) if len(g) else np.nan
        else:
            row.update(market_breadth_snapshot(sub, trad))
        if ret_col in g.columns:
            r = pd.to_numeric(g[ret_col], errors="coerce").dropna()
            row["pool_fwd_ret"] = float(r.mean()) if len(r) else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def breadth_state_daily(
    panel: pd.DataFrame,
    indicators: list[str] | None = None,
    n_states: int = 3,
    ret_col: str = "fwd_ret",
) -> pd.DataFrame:
    """按全样本分位数把交易日划为低/中/高广度状态，并附当日等权收益。

    仅使用截至 cutoff 的市场广度对「当日」状态分层，再观察事后 fwd_ret；
    分位阈值来自样本内全期，属于描述性状态分层，不构成可交易择时回测。
    """
    cols = ["indicator", "state", "trade_date", "indicator_value", "pool_fwd_ret", "n_tradable"]
    if panel.empty:
        return pd.DataFrame(columns=cols)
    market = daily_market_table(panel, ret_col=ret_col)
    indicators = list(indicators or BREADTH_STATE_INDICATORS)
    labels = ["低", "中", "高"] if n_states == 3 else [f"Q{i + 1}" for i in range(n_states)]
    rows = []
    for ind in indicators:
        if ind not in market.columns:
            continue
        valid = market.dropna(subset=[ind])
        if valid.empty:
            continue
        if valid[ind].nunique() >= n_states:
            state = pd.qcut(valid[ind].rank(method="first"), q=n_states, labels=labels)
        else:
            state = pd.Series(["全部"] * len(valid), index=valid.index)
        for (_, r), st in zip(valid.iterrows(), state):
            rows.append({
                "indicator": ind, "state": str(st), "trade_date": r["trade_date"],
                "indicator_value": float(r[ind]),
                "pool_fwd_ret": float(r["pool_fwd_ret"]) if pd.notna(r.get("pool_fwd_ret", np.nan)) else np.nan,
                "n_tradable": int(r["n_tradable"]),
            })
    return pd.DataFrame(rows, columns=cols)


def breadth_state_summary(
    panel: pd.DataFrame,
    indicators: list[str] | None = None,
    n_states: int = 3,
    ret_col: str = "fwd_ret",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回（逐日状态明细，状态汇总）。超额=状态内日均池收益 − 全样本日均池收益。"""
    daily = breadth_state_daily(panel, indicators=indicators, n_states=n_states, ret_col=ret_col)
    cols = ["indicator", "state", "n_days", "mean_indicator", "mean_pool_ret", "mean_excess",
            "nw_t_ret", "nw_t_excess", "ci_lo", "ci_hi"]
    if daily.empty:
        return daily, pd.DataFrame(columns=cols)
    rows = []
    for ind, gi in daily.groupby("indicator", sort=False):
        base = pd.to_numeric(gi["pool_fwd_ret"], errors="coerce").dropna()
        base_mean = float(base.mean()) if len(base) else np.nan
        for st, g in gi.groupby("state", sort=True):
            r = pd.to_numeric(g["pool_fwd_ret"], errors="coerce").dropna()
            if r.empty:
                continue
            excess = r - base_mean
            hac_r = newey_west_t(r)
            hac_e = newey_west_t(excess)
            ci = bootstrap_ci(excess, n_boot=1000, block=5, seed=0) if len(excess) >= 2 else {"lo": np.nan, "hi": np.nan}
            rows.append({
                "indicator": ind, "state": st, "n_days": int(len(r)),
                "mean_indicator": float(g["indicator_value"].mean()),
                "mean_pool_ret": float(r.mean()), "mean_excess": float(excess.mean()),
                "nw_t_ret": float(hac_r["t"]), "nw_t_excess": float(hac_e["t"]),
                "ci_lo": float(ci["lo"]), "ci_hi": float(ci["hi"]),
            })
    out = pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)
    return daily, out
