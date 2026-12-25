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
    """把逐笔成交表（含 trade_date/status/net_return）汇总成逐日等权交易收益。

    规则：当日 FILLED 的交易等权平均；没有成交的交易日不补 0（由调用方决定如何对齐日历）。
    注意：`account_return` 是账户累计收益率、且只出现在有交易行情的日期，不能当作逐日收益；
    传入包含非空 `account_return` 的成交表会直接报错。账户逐日收益请使用完整 NAV 序列的
    `nav["daily_return"]`（含无交易日与顺延盯市日，见 `nav_daily_returns`）。
    """
    if trades.empty:
        return pd.Series(dtype="float64")
    if "account_return" in trades.columns and trades["account_return"].notna().any():
        raise ValueError(
            "account_return 是累计收益且不含无交易日，不能推断逐日收益；"
            "请使用完整 NAV 的 daily_return，或显式删除 account_return 后仅做逐笔归因"
        )
    filled = trades[trades["status"] == "FILLED"].dropna(subset=["net_return"])
    if filled.empty:
        return pd.Series(dtype="float64")
    return filled.groupby("trade_date")["net_return"].mean().sort_index()


def nav_daily_returns(nav: pd.DataFrame) -> pd.Series:
    """从完整 NAV 表取账户逐日收益（含无交易日 0 与顺延持仓盯市），index=trade_date。"""
    if nav is None or nav.empty:
        return pd.Series(dtype="float64")
    if "daily_return" not in nav.columns:
        raise KeyError("NAV 表缺少 daily_return 列")
    return nav.set_index("trade_date")["daily_return"].astype("float64").sort_index()

def account_metrics(nav: pd.DataFrame) -> dict:
    """完整账户口径：无有效净值或收益的日期不允许被 dropna 后拼接。"""
    r = nav_daily_returns(nav)
    bad = ~np.isfinite(r)
    if "valuation_status" in nav:
        bad = bad | nav.set_index("trade_date")["valuation_status"].eq("invalid").reindex(r.index)
    result = {"account_invalid_days": int(bad.sum()),
              "account_stale_days": int(nav["valuation_status"].eq("stale").sum()) if "valuation_status" in nav else 0}
    if bad.any() or r.empty:
        return {**result, "account_metrics_status": "unavailable"}
    ast = performance_stats(r)
    from tail_close.analysis.stats import newey_west_t
    return {**result, "account_metrics_status": "available",
            **{"account_" + k: ast.get(k) for k in ("total_return", "annualized_return", "max_drawdown", "avg_daily")},
            "account_nw_t": newey_west_t(r)["t"] if len(r) > 2 else None}
