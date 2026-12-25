"""回测引擎（Phase 1 骨架）：T 日尾盘信号 → T 日尾盘买入 → T+1 卖出。

只做"逐笔成交与成本"的记账，不做收益预测。所有约束都显式建模：

1. T+1 制度：T 日买入的股票，最早 T+1 才能卖。
2. 涨停买不到：入场时点价格已触及涨停价 → 该笔**跳过**（不得假设成交）。
3. 跌停卖不出：T+1 卖出时点触及跌停价 → **顺延**到下一个可卖日。
4. 停牌不可交易：停牌日（241 根全 0 填充）不得买、不得卖。
5. 成本：双边佣金（含最低 5 元）、卖出印花税、过户费、双边滑点。

本模块**不产生任何策略有效性结论**；没有真实数据时不得用合成数据宣称回测结果。
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class CostModel:
    commission_rate: float = 0.00025  # 佣金，双边
    min_commission: float = 5.0       # 单笔最低佣金（元）
    stamp_duty_rate: float = 0.0005   # 印花税，仅卖出
    transfer_fee_rate: float = 0.00001  # 过户费，双边
    slippage_rate: float = 0.0005     # 滑点：买贵、卖贱各 0.05%


def buy_cost(amount: float, cost: CostModel) -> float:
    """买入费用 = 佣金（有最低）+ 过户费。"""
    commission = max(amount * cost.commission_rate, cost.min_commission)
    transfer = amount * cost.transfer_fee_rate
    return commission + transfer


def sell_cost(amount: float, cost: CostModel) -> float:
    """卖出费用 = 佣金 + 印花税 + 过户费。"""
    commission = max(amount * cost.commission_rate, cost.min_commission)
    stamp = amount * cost.stamp_duty_rate
    transfer = amount * cost.transfer_fee_rate
    return commission + stamp + transfer


def net_return(entry: float, exit_: float, cost: CostModel, capital_per_trade: float) -> float:
    """一笔交易（含滑点、佣金、印花税）的净收益率。"""
    buy_px = entry * (1 + cost.slippage_rate)
    sell_px = exit_ * (1 - cost.slippage_rate)
    shares = int(capital_per_trade // buy_px // 100) * 100
    if shares <= 0:
        return float("nan")
    buy_amount = shares * buy_px
    sell_amount = shares * sell_px
    total_cost = buy_cost(buy_amount, cost) + sell_cost(sell_amount, cost)
    return (sell_amount - buy_amount - total_cost) / buy_amount


@dataclass
class Trade:
    trade_date: str
    security_id: str
    status: str  # FILLED / SKIP_LIMIT_UP / SKIP_SUSPENDED / SKIP_NO_PRICE / DEFERRED
    entry_price: float | None = None
    exit_price: float | None = None
    exit_date: str | None = None
    gross_return: float | None = None
    net_return: float | None = None
    note: str = ""
    account_return: float | None = None
    requested_shares: int | None = None
    filled_shares: int | None = None
    available_volume: float | None = None
    partial_fill: bool | None = None
    exit_filled_shares: float | None = None
    exit_remaining_shares: float | None = None
    exit_cash: float | None = None
    exit_evidence: str | None = None
    exit_observed_volume: float | None = None


def simulate_day(
    trade_date: str,
    selected: list[str],
    entry_price: pd.Series,
    exit_price: pd.Series,
    exit_date: str = "",
    entry_blocked: pd.Series | None = None,
    exit_blocked: pd.Series | None = None,
    cost: CostModel | None = None,
    capital: float = 1_000_000.0,
) -> list[Trade]:
    """单日信号 → 逐笔成交记录。

    entry_price / exit_price: index=security_id，分别为入场分钟价与 T+1 卖出价。
    entry_blocked: 涨停 或 停牌（True = 买不到）。
    exit_blocked: 跌停 或 停牌（True = 卖不出 → DEFERRED）。
    """
    cost = cost or CostModel()
    trades: list[Trade] = []
    if not selected:
        return trades
    per = capital / len(selected)

    for sid in selected:
        px_in = entry_price.get(sid, float("nan"))
        if pd.isna(px_in) or px_in <= 0:
            trades.append(Trade(trade_date, sid, "SKIP_NO_PRICE", note="入场分钟无成交"))
            continue
        if entry_blocked is not None and bool(entry_blocked.get(sid, False)):
            trades.append(Trade(trade_date, sid, "SKIP_LIMIT_UP", entry_price=float(px_in)))

            continue
        px_out = exit_price.get(sid, float("nan"))
        if pd.isna(px_out) or px_out <= 0:
            trades.append(Trade(trade_date, sid, "DEFERRED", entry_price=float(px_in), note="T+1 无价格"))
            continue
        if exit_blocked is not None and bool(exit_blocked.get(sid, False)):
            trades.append(Trade(trade_date, sid, "DEFERRED", entry_price=float(px_in), note="T+1 跌停/停牌"))
            continue

        r_net = net_return(float(px_in), float(px_out), cost, per)
        trades.append(
            Trade(
                trade_date=trade_date,
                security_id=sid,
                status="FILLED",
                entry_price=float(px_in),
                exit_price=float(px_out),
                exit_date=exit_date,
                gross_return=float(px_out) / float(px_in) - 1.0,
                net_return=float(r_net),
            )
        )
    return trades


def summarize(trades: list[Trade]) -> dict:
    """把逐笔记录汇总成指标。只统计 FILLED 的交易。"""
    filled = [t for t in trades if t.status == "FILLED" and t.net_return is not None]
    if not filled:
        return {"n_filled": 0, "n_skipped": len(trades), "win_rate": None, "mean_net_return": None}
    rets = pd.Series([t.net_return for t in filled], dtype="float64")
    return {
        "n_filled": len(filled),
        "n_skipped": len(trades) - len(filled),
        "win_rate": float((rets > 0).mean()),
        "mean_net_return": float(rets.mean()),
        "median_net_return": float(rets.median()),
        "sum_net_return": float(rets.sum()),
    }
