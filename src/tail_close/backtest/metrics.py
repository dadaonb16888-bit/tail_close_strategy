"""Phase 3：组合绩效指标（从逐日收益序列出发）。"""
from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS_PER_YEAR = 242


def equity_curve(daily_returns: pd.Series) -> pd.Series:
    """(1 + r) 累乘。daily_returns: index=trade_date。"""
    r = pd.Series(daily_returns, dtype="float64").fillna(0.0)
    return (1.0 + r).cumprod()


def max_drawdown(equity: pd.Series) -> float:
    """最大回撤（负数，如 -0.12 表示 -12%）。"""
    if equity.empty:
        return float("nan")
    # 初始权益 1.0 必须纳入回撤高点，否则首日亏损会被漏记
    eq = pd.concat([pd.Series([1.0], dtype="float64"), pd.Series(equity, dtype="float64").reset_index(drop=True)], ignore_index=True)
    peak = eq.cummax()
    dd = eq / peak - 1.0
    return float(dd.min())


def performance_stats(daily_returns: pd.Series, periods_per_year: int = TRADING_DAYS_PER_YEAR) -> dict:
    """日收益序列 → 年化收益、波动、夏普、最大回撤、卡玛、胜率。"""
    r = pd.Series(daily_returns, dtype="float64").dropna()
    n = len(r)
    if n == 0:
        return {"n_days": 0}
    eq = equity_curve(r)
    total = float(eq.iloc[-1] - 1.0)
    ann_ret = float((1.0 + total) ** (periods_per_year / n) - 1.0) if n > 0 else float("nan")
    ann_vol = float(r.std(ddof=1) * np.sqrt(periods_per_year)) if n > 1 else float("nan")
    sharpe = float((r.mean() * periods_per_year) / ann_vol) if ann_vol and ann_vol > 0 else float("nan")
    mdd = max_drawdown(eq)
    calmar = float(ann_ret / abs(mdd)) if mdd and mdd < 0 else float("nan")
    return {
        "n_days": n,
        "total_return": total,
        "annualized_return": ann_ret,
        "annualized_vol": ann_vol,
        "sharpe": sharpe,
        "max_drawdown": mdd,
        "calmar": calmar,
        "win_rate": float((r > 0).mean()),
        "avg_daily": float(r.mean()),
    }


def daily_portfolio_returns(trades: pd.DataFrame) -> pd.Series:
    """把逐笔成交表（含 trade_date/status/net_return）汇总成逐日等权组合收益。

    规则：当日 FILLED 的交易等权平均；没有成交的交易日不补 0（由调用方决定如何对齐日历）。
    """
    if trades.empty:
        return pd.Series(dtype="float64")
    # 新账本提供账户口径的累计收益率；与逐笔交易等权平均严格区分
    if "account_return" in trades.columns and trades["account_return"].notna().any():
        acct = trades.dropna(subset=["account_return"])
        return acct.groupby("trade_date")["account_return"].last().sort_index().astype("float64")
    filled = trades[trades["status"] == "FILLED"].dropna(subset=["net_return"])
    if filled.empty:
        return pd.Series(dtype="float64")
    return filled.groupby("trade_date")["net_return"].mean().sort_index()