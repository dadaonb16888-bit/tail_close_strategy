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


def _hac_joint_state_contrast(states: pd.Series, y: pd.Series, target: str, lag: int | None = None) -> dict:
    """完整交易日序列上的联合 OLS + Newey-West HAC：检验 target 状态均值 − 基准均值。

    y_t = Σ_s β_s · 1[state_t=s] + e_t；基准均值 = Σ_s (n_s/N) β_s。
    对比向量 c = e_target − w，t = c'β / sqrt(c' V c)，V 为完整序列的 HAC 协方差。
    这样非目标状态的日期仍留在时间轴上，间隔不等的同组日期不会被误当作相邻交易日。
    """
    df = pd.DataFrame({"state": states.astype(str).values, "y": pd.to_numeric(y, errors="coerce").values})
    df = df[df["y"].notna()].reset_index(drop=True)
    n = len(df)
    if n == 0 or target not in set(df["state"]):
        return {"mean_state": np.nan, "mean_benchmark": np.nan, "diff": np.nan, "t": np.nan, "lag": 0}
    uniq = sorted(df["state"].unique())
    k = len(uniq)
    D = np.column_stack([(df["state"].values == s).astype(float) for s in uniq])
    yy = df["y"].values
    xtx_inv = np.linalg.pinv(D.T @ D)
    beta = xtx_inv @ (D.T @ yy)
    resid = yy - D @ beta
    if lag is None:
        lag = int(np.floor(4 * (n / 100) ** (2 / 9)))
    lag = max(0, min(int(lag), n - 1))
    U = D * resid[:, None]
    S = U.T @ U
    for j in range(1, lag + 1):
        w = 1.0 - j / (lag + 1)
        G = U[j:].T @ U[:-j]
        S += w * (G + G.T)
    V = xtx_inv @ S @ xtx_inv
    counts = D.sum(axis=0)
    weights = counts / n
    c = -weights.copy()
    c[uniq.index(target)] += 1.0
    diff = float(c @ beta)
    var = float(c @ V @ c)
    t = diff / np.sqrt(var) if var > 1e-18 else np.nan
    idx = uniq.index(target)
    mean_state = float(beta[idx])
    mean_benchmark = float(weights @ beta)
    return {"mean_state": mean_state, "mean_benchmark": mean_benchmark, "diff": diff,
            "t": float(t), "lag": lag}


def _block_bootstrap_contrast(
    states: pd.Series, y: pd.Series, target: str, n_boot: int = 1000, block: int = 5, seed: int = 0
) -> dict:
    """按完整交易日顺序做配对块状 bootstrap，重估 target 均值 − 基准均值。"""
    df = pd.DataFrame({"state": states.astype(str).values, "y": pd.to_numeric(y, errors="coerce").values}).dropna()
    n = len(df)
    if n < 2 or target not in set(df["state"]):
        return {"lo": np.nan, "hi": np.nan}
    st = (df["state"].values == target).astype(float)
    yy = df["y"].values.astype(float)
    rng = np.random.default_rng(seed)
    n_blocks = int(np.ceil(n / block))
    vals = []
    for _ in range(n_boot):
        starts = rng.integers(0, n, n_blocks)
        idx = (starts[:, None] + np.arange(block)).reshape(-1)[:n] % n
        s_draw, y_draw = st[idx], yy[idx]
        n_t = s_draw.sum()
        if n_t < 1:
            continue
        vals.append((s_draw @ y_draw) / n_t - y_draw.mean())
    if not vals:
        return {"lo": np.nan, "hi": np.nan}
    lo, hi = np.percentile(vals, [2.5, 97.5])
    return {"lo": float(lo), "hi": float(hi)}


def breadth_state_daily(
    panel: pd.DataFrame,
    indicators: list[str] | None = None,
    n_states: int = 3,
    ret_col: str = "fwd_ret",
    mode: str = "descriptive",
    min_history: int = 20,
) -> pd.DataFrame:
    """按广度状态给交易日分层，并附当日等权池收益。

    mode:
      - "descriptive"（默认）：全样本分位数阈值，仅用于描述性状态分层，不构成可交易择时回测；
      - "causal"：每个交易日 t 的阈值只取自 t 之前的 min_history 个历史交易日（扩展窗口），
        早于 min_history 的日期标为「历史不足」；追加未来日期不会改变任何历史日期的状态，
        可用于检验择时/样本外稳定性。
    """
    if mode not in {"descriptive", "causal"}:
        raise ValueError("mode 必须是 descriptive 或 causal")
    if n_states < 2:
        raise ValueError("n_states 必须 >= 2")
    cols = ["indicator", "state", "trade_date", "indicator_value", "pool_fwd_ret", "n_tradable"]
    if panel.empty:
        return pd.DataFrame(columns=cols)
    market = daily_market_table(panel, ret_col=ret_col).sort_values("trade_date").reset_index(drop=True)
    indicators = list(indicators or BREADTH_STATE_INDICATORS)
    labels = ["低", "中", "高"] if n_states == 3 else [f"Q{i + 1}" for i in range(n_states)]
    rows = []
    for ind in indicators:
        if ind not in market.columns:
            continue
        valid = market.dropna(subset=[ind]).sort_values("trade_date").reset_index(drop=True)
        if valid.empty:
            continue
        if mode == "descriptive":
            if valid[ind].nunique() >= n_states:
                state = pd.qcut(valid[ind].rank(method="first"), q=n_states, labels=labels)
            else:
                state = pd.Series(["全部"] * len(valid), index=valid.index)
            states_list = [str(x) for x in state]
        else:
            vals = valid[ind].astype(float).values
            states_list = []
            probs = [i / n_states for i in range(1, n_states)]
            for i, v in enumerate(vals):
                if i < max(int(min_history), 2):
                    states_list.append("历史不足")
                    continue
                hist = vals[:i]
                thresholds = np.quantile(hist, probs)
                q = int(np.searchsorted(thresholds, v, side="right"))
                q = min(max(q, 0), n_states - 1)
                states_list.append(labels[q])
        for i, r in valid.iterrows():
            rows.append({
                "indicator": ind, "state": states_list[i], "trade_date": r["trade_date"],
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
    mode: str = "descriptive",
    min_history: int = 20,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回（逐日状态明细，状态汇总）。

    超额 = 状态内日均池收益 − 全样本日均池收益；显著性使用完整交易日序列上的
    联合分组 OLS + Newey-West HAC（不是只拿状态内日期当相邻交易日）；bootstrap
    也按完整交易日顺序做块状重采样。
    """
    daily = breadth_state_daily(
        panel, indicators=indicators, n_states=n_states, ret_col=ret_col,
        mode=mode, min_history=min_history,
    )
    cols = ["indicator", "state", "n_days", "mean_indicator", "mean_pool_ret", "mean_benchmark",
            "mean_excess", "nw_t_ret", "nw_t_excess", "ci_lo", "ci_hi", "n_days_total"]
    if daily.empty:
        return daily, pd.DataFrame(columns=cols)
    rows = []
    for ind, gi in daily.groupby("indicator", sort=False):
        gi = gi.sort_values("trade_date").reset_index(drop=True)
        base = pd.to_numeric(gi["pool_fwd_ret"], errors="coerce")
        n_total = int(base.notna().sum())
        for st in [s for s in gi["state"].unique() if s != "历史不足"]:
            g = gi[gi["state"] == st]
            r = pd.to_numeric(g["pool_fwd_ret"], errors="coerce").dropna()
            if r.empty:
                continue
            joint = _hac_joint_state_contrast(gi["state"], base, st)
            ci = _block_bootstrap_contrast(gi["state"], base, st, n_boot=1000, block=5, seed=0)
            rows.append({
                "indicator": ind, "state": st, "n_days": int(len(r)),
                "mean_indicator": float(g["indicator_value"].mean()),
                "mean_pool_ret": float(r.mean()),
                "mean_benchmark": float(joint["mean_benchmark"]),
                "mean_excess": float(joint["diff"]),
                "nw_t_ret": float(joint["t"]),
                "nw_t_excess": float(joint["t"]),
                "ci_lo": float(ci["lo"]), "ci_hi": float(ci["hi"]),
                "n_days_total": n_total,
            })
    out = pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame(columns=cols)
    return daily, out
