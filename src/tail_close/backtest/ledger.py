"""逐日资金账本：把「T 日买 → T+1 卖」以及跌停/停牌顺延真正记账到底。

与 engine.simulate_day（只做单日单笔）的区别：
- 持仓跨日保留；每天先尝试卖出所有 entry_date < 当日的持仓（T+1 制度）；
- 跌停 / 停牌 / 无价格 → 继续持有，下一交易日再试（顺延），直到卖出成功或回测结束；
- 回测结束仍未卖出的持仓标 OPEN_AT_END（不计入 FILLED 收益）。
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from tail_close.backtest.engine import CostModel, Trade, buy_cost, sell_cost


@dataclass
class Position:
    security_id: str
    entry_date: str
    entry_price: float
    shares: int
    buy_amount: float  # 含滑点的买入金额
    buy_fee: float
    entry_adj: float = 1.0
    deferred_days: int = 0


class PortfolioLedger:
    """逐日持仓账本。

    initial_cash=None → 无现金约束（每笔按调用方给的 per_position_capital 独立定额，默认行为）；
    initial_cash=金额   → 现金约束模式：开仓扣现金（含费用），平仓回现金，现金不够就跳过（SKIP_SIZE）。
    """

    def __init__(self, cost: CostModel, initial_cash: float | None = None) -> None:
        self.cost = cost
        self.initial_cash = float(initial_cash) if initial_cash is not None else None
        self.cash = float(initial_cash) if initial_cash is not None else float("inf")
        self.positions: dict[str, Position] = {}
        self.trades: list[Trade] = []
        self.nav_events: list[dict] = []

    # ------------------------------------------------------------ 资金
    def open_cost(self) -> float:
        """当前持仓占用的成本（含买入费用）。"""
        return float(sum(p.buy_amount + p.buy_fee for p in self.positions.values()))

    def equity(self, prices: pd.Series | dict | None = None) -> float:
        """账户权益。prices 缺失时持仓按成本口径；提供则按市价盯市。"""
        if prices is None:
            return float(self.cash + self.open_cost())
        total = float(self.cash) if self.initial_cash is not None else 0.0
        for sid, pos in self.positions.items():
            px = prices.get(sid, float("nan")) if hasattr(prices, "get") else float("nan")
            if px is None or pd.isna(px) or float(px) <= 0:
                px = pos.entry_price
            total += pos.shares * float(px)
        return float(total)

    def record_nav(self, day: str, prices: pd.Series | dict | None = None) -> None:
        """记录每日收盘后的现金、持仓市值与账户净值（仅现金约束账户）。"""
        if self.initial_cash is None:
            return
        eq = self.equity(prices)
        suspended = sum(1 for p in self.positions.values() if p.deferred_days > 0)
        row = {
            "trade_date": str(day),
            "cash": float(self.cash),
            "n_positions": len(self.positions),
            "n_deferred_positions": suspended,
            "equity": eq,
            "account_return": eq / self.initial_cash - 1.0 if self.initial_cash > 0 else float("nan"),
        }
        if self.nav_events and self.nav_events[-1]["trade_date"] == row["trade_date"]:
            self.nav_events[-1] = row
        else:
            self.nav_events.append(row)

    def nav_frame(self) -> pd.DataFrame:
        if not self.nav_events:
            return pd.DataFrame(columns=["trade_date", "cash", "n_positions", "n_deferred_positions", "equity", "account_return"])
        df = pd.DataFrame(self.nav_events)
        df["daily_return"] = df["equity"].pct_change()
        if len(df):
            df.loc[df.index[0], "daily_return"] = df.loc[df.index[0], "equity"] / self.initial_cash - 1.0
        return df

    # ------------------------------------------------------------ 开仓
    def open_positions(
        self,
        trade_date: str,
        selected: list[str],
        entry_price: pd.Series,
        entry_blocked: pd.Series | None,
        per_position_capital: float,
        entry_volume: pd.Series | None = None,
        entry_adj: pd.Series | None = None,
    ) -> int:
        opened = 0
        for sid in selected:
            px = entry_price.get(sid, float("nan"))
            if pd.isna(px) or px <= 0:
                self.trades.append(Trade(trade_date, sid, "SKIP_NO_PRICE", note="入场分钟无成交"))
                continue
            if entry_volume is not None:
                vol = entry_volume.get(sid, float("nan"))
                if pd.isna(vol) or float(vol) <= 0:
                    self.trades.append(Trade(trade_date, sid, "SKIP_NO_VOLUME", entry_price=float(px), note="入场分钟零成交量"))
                    continue
            if entry_blocked is not None and bool(entry_blocked.get(sid, False)):
                self.trades.append(Trade(trade_date, sid, "SKIP_LIMIT_UP", entry_price=float(px)))
                continue
            if sid in self.positions:
                # 同一只股票还有未了结的顺延持仓，不再重复开仓
                continue
            budget = min(float(per_position_capital), self.cash) if self.initial_cash is not None else float(per_position_capital)
            buy_px = float(px) * (1 + self.cost.slippage_rate)
            shares = int(budget // buy_px // 100) * 100
            if shares <= 0:
                note = "现金不足买 100 股" if self.initial_cash is not None else "资金不足 100 股"
                self.trades.append(Trade(trade_date, sid, "SKIP_SIZE", entry_price=float(px), note=note))
                continue
            buy_amount = shares * buy_px
            fee = buy_cost(buy_amount, self.cost)
            if self.initial_cash is not None:
                # 现金约束下要把费用算进预算：不够就每次减 1 手（100 股）直到买得起
                while shares > 0 and buy_amount + fee > budget + 1e-9:
                    shares -= 100
                    buy_amount = shares * buy_px
                    fee = buy_cost(buy_amount, self.cost) if shares > 0 else 0.0
                if shares <= 0:
                    self.trades.append(Trade(trade_date, sid, "SKIP_SIZE", entry_price=float(px), note="现金不足"))
                    continue
                if buy_amount + fee > self.cash + 1e-9:
                    self.trades.append(Trade(trade_date, sid, "SKIP_SIZE", entry_price=float(px), note="现金不足"))
                    continue
            adj = entry_adj.get(sid, 1.0) if entry_adj is not None else 1.0
            if pd.isna(adj) or float(adj) <= 0:
                adj = 1.0
            self.cash -= buy_amount + fee
            self.positions[sid] = Position(
                security_id=sid, entry_date=trade_date, entry_price=float(px),
                shares=shares, buy_amount=buy_amount, buy_fee=fee,
                entry_adj=float(adj),
            )
            opened += 1
        return opened

    # ------------------------------------------------------------ 平仓
    def try_close(
        self,
        day: str,
        exit_price: pd.Series,
        exit_blocked: pd.Series | None,
        exit_adj: pd.Series | None = None,
    ) -> int:
        """在 `day` 日尝试卖出所有 T 日及之前买入的持仓，返回当日成功卖出笔数。"""
        closed = 0
        for sid in sorted(self.positions):
            pos = self.positions[sid]
            if pos.entry_date >= day:
                continue  # T+1 制度：买入当天不可卖
            px = exit_price.get(sid, float("nan"))
            reason = ""
            if pd.isna(px) or px <= 0:
                reason = "停牌/无价格"
            elif exit_blocked is not None and bool(exit_blocked.get(sid, False)):
                reason = "跌停/不可卖"
            if reason:
                pos.deferred_days += 1
                self.trades.append(
                    Trade(
                        trade_date=pos.entry_date,
                        security_id=sid,
                        status="DEFERRED",
                        entry_price=pos.entry_price,
                        exit_date=day,
                        note=reason,
                    )
                )
                continue
            sell_px = float(px) * (1 - self.cost.slippage_rate)
            # 含公司行为的总回报：复权因子变化折成现金（分红/拆股经济等价）
            adj_now = exit_adj.get(sid, 1.0) if exit_adj is not None else 1.0
            if pd.isna(adj_now) or float(adj_now) <= 0:
                adj_now = 1.0
            adj_ratio = float(adj_now) / pos.entry_adj if pos.entry_adj > 0 else 1.0
            sell_amount = pos.shares * sell_px * adj_ratio
            fee = sell_cost(sell_amount, self.cost)
            net = (sell_amount - pos.buy_amount - pos.buy_fee - fee) / pos.buy_amount
            self.cash += sell_amount - fee
            del self.positions[sid]
            acct_ret = None
            if self.initial_cash is not None and self.initial_cash > 0:
                acct_ret = self.equity() / self.initial_cash - 1.0
            self.trades.append(
                Trade(
                    trade_date=pos.entry_date,
                    security_id=sid,
                    status="FILLED",
                    entry_price=pos.entry_price,
                    exit_price=float(px),
                    exit_date=day,
                    gross_return=float(px) * adj_ratio / pos.entry_price - 1.0,
                    net_return=float(net),
                    account_return=acct_ret,
                )
            )
            closed += 1
        return closed

    def mark_open_at_end(self) -> None:
        """回测结束仍未卖出的持仓：显式标记，不当作已实现收益。"""
        for pos in self.positions.values():
            self.trades.append(
                Trade(
                    trade_date=pos.entry_date,
                    security_id=pos.security_id,
                    status="OPEN_AT_END",
                    entry_price=pos.entry_price,
                    note="回测结束时仍未卖出",
                )
            )
        self.positions.clear()

    def to_frame(self) -> pd.DataFrame:
        if not self.trades:
            return pd.DataFrame(columns=list(Trade.__dataclass_fields__.keys()))
        return pd.DataFrame([t.__dict__ for t in self.trades])


def daily_summary_from_trades(trades: pd.DataFrame) -> pd.DataFrame:
    """按开仓日（trade_date）汇总：成交数、跳过数、胜率、平均/中位/合计净收益。"""
    if trades.empty:
        return pd.DataFrame()
    rows = []
    for day, g in trades.groupby("trade_date", sort=True):
        filled = g[g["status"] == "FILLED"].dropna(subset=["net_return"])
        if len(filled):
            r = filled["net_return"].astype(float)
            rows.append({
                "trade_date": day, "n_filled": int(len(filled)), "n_skipped": int(len(g) - len(filled)),
                "win_rate": float((r > 0).mean()), "mean_net_return": float(r.mean()),
                "median_net_return": float(r.median()), "sum_net_return": float(r.sum()),
            })
        else:
            rows.append({
                "trade_date": day, "n_filled": 0, "n_skipped": int(len(g)),
                "win_rate": float("nan"), "mean_net_return": float("nan"),
                "median_net_return": float("nan"), "sum_net_return": float("nan"),
            })
    return pd.DataFrame(rows)