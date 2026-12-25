"""逐日账本（T+1 与跌停/停牌顺延）测试（合成数据，仅验证记账逻辑）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.backtest.engine import CostModel
from tail_close.backtest.ledger import PortfolioLedger, daily_summary_from_trades
from tail_close.backtest.pipeline import BacktestConfig, run_backtest
from tail_close.data.sessions import Board, expected_time_labels
from tail_close.signals.definitions import S1

pytestmark = pytest.mark.synthetic


def _ledger():
    return PortfolioLedger(CostModel())


def test_t_plus_1_discipline():
    led = _ledger()
    led.open_positions("20240102", ["A"], pd.Series({"A": 10.0}), None, 100_000.0)
    assert led.open_positions("20240102", ["A"], pd.Series({"A": 10.0}), None, 100_000.0) == 0  # 已有持仓，不重复开
    # 买入当天不能卖
    assert led.try_close("20240102", pd.Series({"A": 10.5}), None) == 0
    assert len(led.positions) == 1
    # T+1 可以卖
    assert led.try_close("20240103", pd.Series({"A": 10.5}), None) == 1
    assert len(led.positions) == 0
    t = led.trades[-1]
    assert t.status == "FILLED" and t.exit_date == "20240103" and t.net_return < t.gross_return


def test_deferred_until_sellable():
    led = _ledger()
    led.open_positions("20240102", ["A"], pd.Series({"A": 10.0}), None, 100_000.0)
    # T+1 跌停 → 顺延
    assert led.try_close("20240103", pd.Series({"A": 9.0}), pd.Series({"A": True})) == 0
    assert len(led.positions) == 1
    # T+2 停牌无价 → 继续顺延
    assert led.try_close("20240104", pd.Series(dtype=float), None) == 0
    assert len(led.positions) == 1
    # T+3 可卖 → 成交
    assert led.try_close("20240105", pd.Series({"A": 9.6}), pd.Series({"A": False})) == 1
    t = led.trades[-1]
    assert t.exit_date == "20240105" and t.trade_date == "20240102"


def test_open_at_end_marked_not_filled():
    led = _ledger()
    led.open_positions("20240102", ["A"], pd.Series({"A": 10.0}), None, 100_000.0)
    led.mark_open_at_end()
    assert len(led.positions) == 0
    t = led.trades[-1]
    assert t.status == "OPEN_AT_END" and t.net_return is None


def test_cash_constrained_ledger_limits_exposure():
    led = PortfolioLedger(CostModel(), initial_cash=10_000.0)
    n = led.open_positions(
        "20240102", ["A", "B", "C"],
        pd.Series({"A": 10.0, "B": 10.0, "C": 10.0}), None, 6_000.0,
    )
    assert n == 2                               # 第三只因现金不足被跳过
    assert any(t.status == "SKIP_SIZE" for t in led.trades)
    assert led.cash < 1_000.0                   # 现金几乎用光
    assert led.equity() == pytest.approx(led.cash + sum(p.shares * 10 for p in led.positions.values()))

    assert led.try_close("20240103", pd.Series({"A": 10.5, "B": 10.2}), None) == 2
    assert len(led.positions) == 0
    assert led.cash > 10_000.0                  # 卖出后现金回补并含盈利
    assert led.equity() == pytest.approx(led.cash)


def test_unconstrained_ledger_keeps_infinite_cash():
    led = _ledger()
    assert led.cash == float("inf")
    led.open_positions("20240102", ["A"], pd.Series({"A": 10.0}), None, 100_000.0)
    assert led.cash == float("inf")


def test_open_skips_blocked_and_no_price():
    led = _ledger()
    n = led.open_positions(
        "20240102", ["A", "B", "C"],
        pd.Series({"A": 10.0, "B": 10.0, "C": float("nan")}),
        pd.Series({"A": True, "B": False, "C": False}), 100_000.0,
    )
    assert n == 1  # 只有 B 成交
    statuses = [t.status for t in led.trades]
    assert statuses == ["SKIP_LIMIT_UP", "SKIP_NO_PRICE"] or set(statuses) == {"SKIP_LIMIT_UP", "SKIP_NO_PRICE"}


def test_daily_summary_from_trades():
    trades = pd.DataFrame({
        "trade_date": ["d1", "d1", "d2"],
        "status": ["FILLED", "SKIP_LIMIT_UP", "OPEN_AT_END"],
        "net_return": [0.02, None, None],
    })
    s = daily_summary_from_trades(trades).set_index("trade_date")
    assert s.loc["d1", "n_filled"] == 1 and s.loc["d1", "n_skipped"] == 1
    assert s.loc["d1", "mean_net_return"] == pytest.approx(0.02)
    assert s.loc["d2", "n_filled"] == 0


# ------------------------------------------------------------ pipeline 层面：T+1 跌停顺延


def _minute_day(day: str, base: float = 10.0) -> pd.DataFrame:
    labels = [t.strftime("%H:%M") for t in expected_time_labels(Board.SH_MAIN)]
    rows = []
    px = base
    for i, lab in enumerate(labels):
        px = px * 1.0002 if i > 0 else base
        rows.append(dict(trade_date=day, timestamp=pd.Timestamp(f"2024-01-02 {lab}:00"), security_id="000001.SZ",
                         open=px, high=px * 1.001, low=px * 0.999, close=px,
                         volume=1_000_000.0, amount=1_000_000.0 * px, pre_close=base))
    return pd.DataFrame(rows)


class _FakeDS:
    def __init__(self, days, minutes, dailies):
        self._days, self._minutes, self._dailies = days, minutes, dailies

    def daily_days(self):
        return self._days

    def load_minute_day(self, day, year=None):
        return self._minutes[day].copy()

    def load_daily_day(self, day):
        return self._dailies[day].copy()


def _daily_row(open_, close, pre):
    return pd.DataFrame([dict(security_id="000001.SZ", open=open_, high=max(open_, close), low=min(open_, close),
                              close=close, pre_close=pre, volume=241_000_000.0, amount=241e7)])


def test_pipeline_defers_exit_on_limit_down_and_exits_next_day(tmp_path):
    days = ["20240101", "20240102", "20240103", "20240104"]
    minutes = {d: _minute_day(d) for d in ("20240102", "20240103", "20240104")}
    dailies = {
        "20240101": _daily_row(10.0, 10.0, 10.0),
        "20240102": _daily_row(10.0, 10.5, 10.0),
        "20240103": _daily_row(9.45, 9.45, 10.5),   # 开盘即跌停（10.5×0.9=9.45）
        "20240104": _daily_row(9.60, 9.60, 9.45),
    }
    ds = _FakeDS(days, minutes, dailies)
    res = run_backtest(ds, BacktestConfig(start="20240101", end="20240104", signal=S1, top_n=1), st_dir=tmp_path)

    filled = res.trades[res.trades["status"] == "FILLED"]
    assert len(filled) == 1
    t = filled.iloc[0]
    assert t["trade_date"] == "20240102"
    assert t["exit_date"] == "20240104"      # 被跌停顺延了一天
    assert t["exit_price"] == pytest.approx(9.60)