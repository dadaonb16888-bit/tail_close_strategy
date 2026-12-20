"""Phase 2：因子检验面板 —— 对每个交易日构造「尾盘因子 × 次日收益」横截面。

前向收益定义与策略一致（毛收益，未扣成本）：
    fwd_ret = T+1 开盘价 / 信号时点下一根 bar 的收盘价 − 1
这样 IC 衡量的就是"14:30 看到因子 → 14:31 买入 → T+1 开盘卖出"这个决策上的信息量。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from tail_close.backtest.pipeline import _daily_panel, _load_minute_day, _minute_standardize
from tail_close.data.tail_slice import extract_tail_slice
from tail_close.data.universe import build_tradable_pool
from tail_close.factors.tail_factors import FACTOR_COLUMNS, compute_tail_factors
from tail_close.analysis.validation import (
    daily_ic,
    factor_correlation,
    ic_summary,
    quantile_returns,
)

DEFAULT_ST_DIR = Path(__file__).resolve().parents[3] / "data" / "metadata" / "st_table"


def _next_label(cutoff: str) -> str:
    t = datetime.strptime(cutoff, "%H:%M") + timedelta(minutes=1)
    return t.strftime("%H:%M")


def build_eval_panel(
    dataset,
    start: str,
    end: str,
    cutoff: str = "14:30",
    st_dir: Path | None = None,
    exclude_st: bool = True,
    drop_unknown_st: bool = False,
) -> pd.DataFrame:
    """逐日构造因子面板（长表）。每行 = 一个交易日的一只可交易股票。"""
    days = [d for d in dataset.daily_days() if start <= d <= end]
    st_dir = st_dir or DEFAULT_ST_DIR
    entry_label = _next_label(cutoff)
    rows = []

    for i in range(1, len(days) - 1):
        prev_day, day, next_day = days[i - 1], days[i], days[i + 1]
        minute_day = _minute_standardize(_load_minute_day(dataset, day, int(day[:4])))
        tail = extract_tail_slice(minute_day)
        if tail.empty:
            continue
        daily_day = _daily_panel(dataset.load_daily_day(day))
        daily_prev = _daily_panel(dataset.load_daily_day(prev_day))
        daily_next = _daily_panel(dataset.load_daily_day(next_day))

        pool = build_tradable_pool(
            minute_day, daily_day.reset_index(), st_dir, day,
            exclude_st=exclude_st, drop_unknown_st=drop_unknown_st,
            cutoff=cutoff,
        ).set_index("security_id")

        factors = compute_tail_factors(tail, cutoff, prev_daily=daily_prev[["volume", "amount"]])
        if factors.empty:
            continue

        entry = tail[tail["timestamp"].dt.strftime("%H:%M") == entry_label].set_index("security_id")["close"]
        exit_ = daily_next["open"].reindex(factors.index) if "open" in daily_next.columns else pd.Series(dtype=float)
        # 含公司行为的总回报：用买入日与卖出日的复权因子之比调整
        if "adj_factor" in daily_day.columns and "adj_factor" in daily_next.columns:
            adj_in = pd.to_numeric(daily_day["adj_factor"], errors="coerce").reindex(factors.index)
            adj_out = pd.to_numeric(daily_next["adj_factor"], errors="coerce").reindex(factors.index)
            ratio = (adj_out / adj_in).where((adj_out > 0) & (adj_in > 0), 1.0)
        else:
            ratio = pd.Series(1.0, index=factors.index)
        fwd = exit_.astype(float) * ratio / entry.reindex(factors.index).astype(float) - 1.0

        p = factors.copy()
        p["fwd_ret"] = fwd.reindex(p.index)
        p["tradable"] = pool["tradable"].reindex(p.index).fillna(False).astype(bool)
        p["is_st"] = pool["is_st"].reindex(p.index).fillna(False).astype(bool)
        p["st_known"] = pool["st_known"].reindex(p.index).fillna(False).astype(bool)
        p["board"] = p.index.map(lambda s: pool["board"].get(s, ""))
        p = p.reset_index()
        p["trade_date"] = day
        rows.append(p)

    if not rows:
        return pd.DataFrame()
    cols = ["trade_date", "security_id", "board", "tradable", "is_st", "st_known", *FACTOR_COLUMNS, "fwd_ret"]
    return pd.concat(rows, ignore_index=True)[cols]


def evaluate_panel(
    panel: pd.DataFrame,
    factor_cols: list[str] | None = None,
    ret_col: str = "fwd_ret",
    n_quantiles: int = 5,
) -> dict:
    """面板 → IC 序列、IC 汇总、分层收益（逐日均值）、因子相关矩阵。"""
    factor_cols = factor_cols or [c for c in FACTOR_COLUMNS if c in panel.columns]
    use = panel[panel["tradable"]].dropna(subset=[ret_col]) if "tradable" in panel.columns else panel.dropna(subset=[ret_col])
    if use.empty:
        return {"ic": pd.DataFrame(), "ic_summary": pd.DataFrame(), "quantile": pd.DataFrame(), "factor_corr": pd.DataFrame()}
    use = use.copy()
    # 因子先做横截面 z-score（逐日），保证 IC 不会被量纲差影响排序（秩相关其实免疫，但统一无害）
    ic_rows, q_rows = {}, {}
    for d, g in use.groupby("trade_date", sort=True):
        ic_rows[d] = daily_ic(g[factor_cols], g[ret_col])
        q_rows[d] = quantile_returns(g[factor_cols], g[ret_col], n_quantiles=n_quantiles)
    ic = pd.DataFrame.from_dict(ic_rows, orient="index").sort_index()
    qs = pd.concat(q_rows, names=["trade_date", "quantile"]).groupby(level="quantile").mean()
    return {
        "ic": ic,
        "ic_summary": ic_summary(ic),
        "quantile": qs,
        "factor_corr": factor_correlation(use[factor_cols]),
    }