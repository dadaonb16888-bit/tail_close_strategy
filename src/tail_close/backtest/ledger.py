"""逐日资金账本：把「T 日买 → T+1 卖」以及跌停/停牌顺延真正记账到底。

与 engine.simulate_day（只做单日单笔）的区别：
- 持仓跨日保留；每天先尝试卖出所有 entry_date < 当日的持仓（T+1 制度）；
- 跌停 / 停牌 / 无价格 / 复权因子异常 → 继续持有，下一交易日再试（顺延），直到卖出成功或回测结束；
- 公司行为统一通过复权因子调整持仓股数：拆股/分红导致的复权比例变化同步体现在
  持仓盯市和卖出结算中，任一端因子缺失或非正则隔离并记录异常，绝不静默补 1；
- 买入和卖出按对应分钟成交量 × 最大参与率限制股数，记录未成交/部分成交；
- 回测结束仍未卖出的持仓标 OPEN_AT_END（不计入 FILLED 收益）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from tail_close.backtest.engine import CostModel, Trade, buy_cost, sell_cost
from tail_close.data.corporate_actions import (
    EXIT_INVALID,
    VALID,
    adjustment_status,
    is_valid_adj,
)

DEFAULT_MAX_PARTICIPATION = 0.10


@dataclass
class Position:
    security_id: str
    entry_date: str
    entry_price: float
    shares: float  # 当前股数（经过拆股/送转等公司行为调整后）
    buy_amount: float  # 含滑点的买入金额（原始成本，不随拆股变化）
    buy_fee: float
    entry_adj: float = 1.0
    deferred_days: int = 0
    initial_shares: float = 0.0
    last_adj: float = 1.0
    adj_tracking: bool = False
    requested_shares: int | None = None
    available_volume: float | None = None
    partial_fill: bool = False
    last_mark: float | None = None
    last_mark_date: str | None = None
    valuation_valid: bool = True
    sold_gross: float = 0.0
    sold_net: float = 0.0

    def __post_init__(self) -> None:
        if self.initial_shares <= 0:
            self.initial_shares = float(self.shares)
        if not self.last_adj:
            self.last_adj = self.entry_adj


class PortfolioLedger:
    """逐日持仓账本。

    initial_cash=None → 无现金约束（每笔按调用方给的 per_position_capital 独立定额，默认行为）；
    initial_cash=金额   → 现金约束模式：开仓扣现金（含费用），平仓回现金，现金不够就跳过（SKIP_SIZE）。
    max_participation   → 单笔最多吃掉入场分钟成交量的比例（volume 单位=股）；None 表示不限制。
    """

    def __init__(
        self,
        cost: CostModel,
        initial_cash: float | None = None,
        max_participation: float | None = DEFAULT_MAX_PARTICIPATION,
    ) -> None:
        self.cost = cost
        self.initial_cash = float(initial_cash) if initial_cash is not None else None
        self.cash = float(initial_cash) if initial_cash is not None else float("inf")
        if max_participation is not None:
            max_participation = float(max_participation)
            if not (max_participation > 0):
                raise ValueError("max_participation 必须为正数或 None")
        self.max_participation = max_participation
        self.positions: dict[str, Position] = {}
        self.trades: list[Trade] = []
        self.nav_events: list[dict] = []
        self.adj_anomalies: list[dict] = []

    # ------------------------------------------------------------ 资金
    def open_cost(self) -> float:
        """当前持仓占用的成本（含买入费用）。"""
        return float(sum(p.buy_amount + p.buy_fee for p in self.positions.values()))

    def equity(self, prices: pd.Series | dict | None = None) -> float:
        """账户权益。缺价沿用最近有效估值；复权异常时不可估值。"""
        total = float(self.cash) if self.initial_cash is not None else 0.0
        for sid, pos in self.positions.items():
            if not pos.valuation_valid:
                return float("nan")
            px = prices.get(sid, float("nan")) if prices is not None else float("nan")
            if pd.isna(px) or not math.isfinite(float(px)) or float(px) <= 0:
                px = pos.last_mark if pos.last_mark is not None else pos.entry_price
            total += pos.shares * float(px)
        return float(total)

    def record_nav(self, day: str, prices: pd.Series | dict | None = None) -> None:
        """记录每日收盘后的现金、持仓市值与账户净值（仅现金约束账户）。"""
        if self.initial_cash is None:
            return
        stale = []
        invalid = []
        for sid, pos in self.positions.items():
            if not pos.valuation_valid:
                invalid.append(sid)
                continue
            px = prices.get(sid, float("nan")) if prices is not None else float("nan")
            if pd.notna(px) and math.isfinite(float(px)) and float(px) > 0:
                pos.last_mark, pos.last_mark_date = float(px), str(day)
            else:
                stale.append(f"{sid}:{pos.last_mark_date}")
        eq = self.equity()
        suspended = sum(1 for p in self.positions.values() if p.deferred_days > 0)
        row = {
            "trade_date": str(day),
            "cash": float(self.cash),
            "n_positions": len(self.positions),
            "n_deferred_positions": suspended,
            "equity": eq,
            "market_value": eq - self.cash,
            "valuation_status": "invalid" if invalid else ("stale" if stale else "valid"),
            "invalid_positions": "|".join(invalid),
            "stale_positions": "|".join(stale),
            "account_return": eq / self.initial_cash - 1.0 if self.initial_cash > 0 else float("nan"),
        }
        if self.nav_events and self.nav_events[-1]["trade_date"] == row["trade_date"]:
            self.nav_events[-1] = row
        else:
            self.nav_events.append(row)

    def nav_frame(self) -> pd.DataFrame:
        if not self.nav_events:
            return pd.DataFrame(columns=["trade_date", "cash", "n_positions", "n_deferred_positions", "equity", "account_return", "daily_return"])
        df = pd.DataFrame(self.nav_events)
        df["daily_return"] = df["equity"].pct_change(fill_method=None)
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
            vol = None
            if entry_volume is not None:
                vv = entry_volume.get(sid, float("nan"))
                if pd.isna(vv) or float(vv) <= 0:
                    self.trades.append(Trade(trade_date, sid, "SKIP_NO_VOLUME", entry_price=float(px), note="入场分钟零成交量"))
                    continue
                vol = float(vv)
            if entry_blocked is not None and bool(entry_blocked.get(sid, False)):
                self.trades.append(Trade(trade_date, sid, "SKIP_LIMIT_UP", entry_price=float(px)))
                continue
            if sid in self.positions:
                # 同一只股票还有未了结的顺延持仓，不再重复开仓
                continue

            # 公司行为：显式传入 entry_adj 时逐只校验；缺失/非正则隔离，不静默按 1.0 处理
            adj_tracking = entry_adj is not None
            if adj_tracking:
                raw_adj = entry_adj.get(sid, float("nan"))
                status = adjustment_status(raw_adj, 1.0) if is_valid_adj(raw_adj) else (
                    "entry_missing_or_invalid"
                )
                if not is_valid_adj(raw_adj):
                    self.adj_anomalies.append({
                        "trade_date": trade_date, "security_id": sid, "phase": "entry",
                        "status": status, "value": None if pd.isna(raw_adj) else float(raw_adj),
                    })
                    self.trades.append(Trade(
                        trade_date, sid, "SKIP_ADJ_INVALID", entry_price=float(px),
                        note="入场复权因子缺失/非正，隔离不开仓",
                    ))
                    continue
                adj_value = float(raw_adj)
                if adjustment_status(adj_value, adj_value) != VALID:
                    raise AssertionError("unreachable")
            else:
                adj_value = 1.0

            budget = min(float(per_position_capital), self.cash) if self.initial_cash is not None else float(per_position_capital)
            buy_px = float(px) * (1 + self.cost.slippage_rate)
            requested_shares = int(budget // buy_px // 100) * 100
            shares = requested_shares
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

            # 流动性容量：volume 单位=股；capacity = 入场分钟成交量 × 最大参与率
            partial_fill = False
            available_capacity = None
            if vol is not None and self.max_participation is not None:
                available_capacity = math.floor(vol * self.max_participation)
                capacity_lot = int(available_capacity // 100) * 100
                if capacity_lot < 100:
                    self.trades.append(Trade(
                        trade_date, sid, "SKIP_LIQUIDITY", entry_price=float(px),
                        requested_shares=int(requested_shares), filled_shares=0,
                        available_volume=float(available_capacity), partial_fill=False,
                        note=f"参与率{self.max_participation:.2%}下可用容量{available_capacity}股，不足1手",
                    ))
                    continue
                if shares > capacity_lot:
                    shares = capacity_lot
                    partial_fill = True
                    buy_amount = shares * buy_px
                    fee = buy_cost(buy_amount, self.cost)
                if self.initial_cash is not None and buy_amount + fee > self.cash + 1e-9:
                    # 现金不足（极小概率：上面已按预算缩过一手，这里再防御）
                    while shares > 0 and buy_amount + fee > self.cash + 1e-9:
                        shares -= 100
                        buy_amount = shares * buy_px
                        fee = buy_cost(buy_amount, self.cost) if shares > 0 else 0.0
                    partial_fill = shares < requested_shares
                    if shares <= 0:
                        self.trades.append(Trade(trade_date, sid, "SKIP_SIZE", entry_price=float(px), note="现金不足"))
                        continue

            self.cash -= buy_amount + fee
            note = ""
            if partial_fill:
                note = f"部分成交：请求{requested_shares}股，受参与率限制成交{shares}股"
            self.positions[sid] = Position(
                security_id=sid, entry_date=trade_date, entry_price=float(px),
                shares=float(shares), buy_amount=buy_amount, buy_fee=fee,
                entry_adj=float(adj_value), last_adj=float(adj_value),
                adj_tracking=adj_tracking, initial_shares=float(shares),
                requested_shares=int(requested_shares), available_volume=available_capacity,
                partial_fill=partial_fill, last_mark=float(px), last_mark_date=trade_date,
            )
            opened += 1
        return opened

    # ------------------------------------------------------------ 平仓
    def _apply_adj(self, pos: Position, adj_now: float) -> None:
        """按复权因子变化同步调整持仓股数：shares *= adj_now / last_adj。"""
        if pos.last_adj <= 0:
            pos.last_adj = pos.entry_adj
        ratio_step = float(adj_now) / float(pos.last_adj)
        if abs(ratio_step - 1.0) > 1e-15:
            pos.shares *= ratio_step
            if pos.last_mark is not None:
                pos.last_mark /= ratio_step
        pos.last_adj = float(adj_now)

    def try_close(
        self,
        day: str,
        exit_price: pd.Series,
        exit_blocked: pd.Series | None,
        exit_adj: pd.Series | None = None,
        exit_volume: pd.Series | None = None,
    ) -> int:
        """在 `day` 日尝试卖出所有 T 日及之前买入的持仓，返回当日完全平仓笔数。exit_volume=None 为旧接口未验证成交量模式；生产入口必须提供。"""
        closed = 0
        for sid in sorted(self.positions):
            pos = self.positions[sid]
            if pos.entry_date >= day:
                continue  # T+1 制度：买入当天不可卖

            # 公司行为处理：先校验复权因子（无论当日是否因跌停/停牌顺延，都要同步股数）
            adj_status = VALID
            adj_now: float | None = None
            if pos.adj_tracking:
                if exit_adj is None:
                    adj_status = EXIT_INVALID
                else:
                    raw = exit_adj.get(sid, float("nan"))
                    if is_valid_adj(raw):
                        adj_now = float(raw)
                    else:
                        adj_status = adjustment_status(pos.entry_adj, raw)
            else:
                if exit_adj is not None:
                    raw = exit_adj.get(sid, float("nan"))
                    adj_status = adjustment_status(None, float(raw) if pd.notna(raw) else None)

            pos.valuation_valid = adj_status == VALID
            if adj_status != VALID:
                self.adj_anomalies.append({
                    "trade_date": day, "security_id": sid, "phase": "exit",
                    "status": adj_status,
                    "value": None if (exit_adj is None or pd.isna(exit_adj.get(sid, float("nan")))) else float(exit_adj.get(sid)),
                })
                pos.deferred_days += 1
                self.trades.append(Trade(
                    trade_date=pos.entry_date, security_id=sid, status="DEFERRED_ADJ_INVALID",
                    entry_price=pos.entry_price, exit_date=day,
                    note="复权因子缺失/非正，隔离顺延",
                ))
                continue
            if adj_now is not None:
                self._apply_adj(pos, adj_now)

            px = exit_price.get(sid, float("nan"))
            reason = ""
            if pd.isna(px) or not math.isfinite(float(px)) or px <= 0:
                reason = "停牌/无价格"
            elif exit_blocked is not None and bool(exit_blocked.get(sid, False)):
                reason = "跌停/不可卖"
            capacity = pos.shares
            vol = None
            evidence = "legacy_unverified" if exit_volume is None else "bar_proxy"
            if exit_volume is not None:
                vol = exit_volume.get(sid, float("nan"))
                if pd.isna(vol) or not math.isfinite(float(vol)) or vol <= 0:
                    evidence = "missing_or_zero"
                    reason = reason or "退出时点无有效成交量"
                else:
                    raw = math.floor(float(vol) * (self.max_participation or 1.0))
                    capacity = pos.shares if raw >= pos.shares else float(raw // 100 * 100)
                    if capacity <= 0:
                        reason = reason or "退出容量不足"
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
                        exit_evidence=evidence, exit_observed_volume=float(vol) if pd.notna(vol) else None,
                    )
                )
                continue

            sell_px = float(px) * (1 - self.cost.slippage_rate)
            sell_amount = capacity * sell_px
            fee = sell_cost(sell_amount, self.cost)
            pos.sold_gross += capacity * float(px)
            pos.sold_net += sell_amount - fee
            self.cash += sell_amount - fee
            remaining = pos.shares - capacity
            if remaining > 1e-9:
                pos.shares = remaining
                pos.deferred_days += 1
                pos.last_mark, pos.last_mark_date = float(px), str(day)
                self.trades.append(Trade(pos.entry_date, sid, "PARTIAL_EXIT",
                    entry_price=pos.entry_price, exit_price=float(px), exit_date=day,
                    exit_filled_shares=capacity, exit_remaining_shares=remaining,
                    exit_cash=sell_amount-fee, exit_evidence=evidence, exit_observed_volume=float(vol) if pd.notna(vol) else None, note="退出容量受限，剩余继续持有"))
                continue
            net = (pos.sold_net - pos.buy_amount - pos.buy_fee) / pos.buy_amount
            gross = pos.sold_gross / (pos.initial_shares * pos.entry_price) - 1.0
            del self.positions[sid]
            acct_ret = None
            if self.initial_cash is not None and self.initial_cash > 0:
                acct_ret = self.equity() / self.initial_cash - 1.0
            note = ""
            if pos.partial_fill:
                note = f"部分成交：请求{pos.requested_shares}股，实际{int(round(pos.initial_shares))}股"
            self.trades.append(
                Trade(
                    trade_date=pos.entry_date,
                    security_id=sid,
                    status="FILLED",
                    entry_price=pos.entry_price,
                    exit_price=float(px),
                    exit_date=day,
                    gross_return=gross,
                    exit_filled_shares=capacity, exit_remaining_shares=0., exit_cash=sell_amount-fee,
                    exit_evidence=evidence, exit_observed_volume=float(vol) if pd.notna(vol) else None,
                    net_return=float(net),
                    account_return=acct_ret,
                    requested_shares=pos.requested_shares,
                    filled_shares=int(round(pos.initial_shares)),
                    available_volume=pos.available_volume,
                    partial_fill=bool(pos.partial_fill),
                    note=note,
                )
            )
            closed += 1
        return closed

    def mark_open_at_end(self) -> None:
        """回测结束仍未卖出的持仓：显式标记，不当作已实现收益。"""
        for pos in self.positions.values():
            note = "回测结束时仍未卖出"
            if pos.partial_fill:
                note += f"；部分成交：请求{pos.requested_shares}股，实际{int(round(pos.initial_shares))}股"
            self.trades.append(
                Trade(
                    trade_date=pos.entry_date,
                    security_id=pos.security_id,
                    status="OPEN_AT_END",
                    exit_remaining_shares=pos.shares,
                    entry_price=pos.entry_price,
                    requested_shares=pos.requested_shares,
                    filled_shares=int(round(pos.initial_shares)),
                    available_volume=pos.available_volume,
                    partial_fill=bool(pos.partial_fill),
                    note=note,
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
