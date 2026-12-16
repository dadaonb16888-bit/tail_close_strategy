"""回测引擎测试（合成数据，仅验证记账逻辑，不代表任何策略结论）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.backtest.engine import (
    CostModel,
    Trade,
    buy_cost,
    net_return,
    sell_cost,
    simulate_day,
    summarize,
)

pytestmark = pytest.mark.synthetic


def test_cost_model_formulas():
    c = CostModel()
    # 小额：佣金触发最低 5 元
    assert buy_cost(1000.0, c) == pytest.approx(5.0 + 1000.0 * c.transfer_fee_rate)
    # 大额：按比例
    assert buy_cost(1_000_000.0, c) == pytest.approx(250.0 + 10.0)
    # 卖出含印花税
    assert sell_cost(1_000_000.0, c) == pytest.approx(250.0 + 500.0 + 10.0)


def test_net_return_reconciles_manual():
    c = CostModel()
    entry, exit_, capital = 10.0, 10.5, 100_000.0
    r = net_return(entry, exit_, c, capital)
    buy_px = entry * (1 + c.slippage_rate)
    sell_px = exit_ * (1 - c.slippage_rate)
    shares = int(capital // buy_px // 100) * 100
    manual = (shares * sell_px - shares * buy_px - buy_cost(shares * buy_px, c) - sell_cost(shares * sell_px, c)) / (shares * buy_px)
    assert r == pytest.approx(manual, rel=1e-12)
    assert r > 0


def test_simulate_day_skips_limit_up_and_defers_limit_down():
    selected = ["A", "B", "C"]
    entry = pd.Series({"A": 10.0, "B": 10.0, "C": 10.0})
    exit_ = pd.Series({"A": 10.5, "B": 9.0, "C": 10.2})
    blocked_in = pd.Series({"A": True, "B": False, "C": False})   # A 涨停买不到
    blocked_out = pd.Series({"A": False, "B": True, "C": False})  # B T+1 跌停卖不出

    trades = simulate_day("20240102", selected, entry, exit_, "20240103", blocked_in, blocked_out)
    by = {t.security_id: t for t in trades}
    assert by["A"].status == "SKIP_LIMIT_UP"
    assert by["B"].status == "DEFERRED"
    assert by["C"].status == "FILLED"
    assert by["C"].exit_date == "20240103"
    assert by["C"].net_return is not None and by["C"].net_return > 0


def test_simulate_day_missing_price():
    trades = simulate_day("20240102", ["A"], pd.Series({"A": float("nan")}), pd.Series({"A": 10.0}))
    assert trades[0].status == "SKIP_NO_PRICE"


def test_summarize_only_counts_filled():
    trades = [
        Trade("d", "A", "FILLED", 10, 10.5, "d1", 0.05, 0.048),
        Trade("d", "B", "FILLED", 10, 9.8, "d1", -0.02, -0.023),
        Trade("d", "C", "SKIP_LIMIT_UP", 10, None, None, None, None),
    ]
    s = summarize(trades)
    assert s["n_filled"] == 2
    assert s["n_skipped"] == 1
    assert s["win_rate"] == pytest.approx(0.5)
    assert s["mean_net_return"] == pytest.approx((0.048 - 0.023) / 2)


def test_capital_split_and_t_plus_1_discipline():
    """资金等分给所有 selected，且卖出日期必须是 T+1（由调用方传入）。"""
    trades = simulate_day(
        "20240102", ["A", "B"], pd.Series({"A": 10.0, "B": 10.0}), pd.Series({"A": 10.1, "B": 10.1}),
        exit_date="20240103", capital=1_000_000.0,
    )
    assert len(trades) == 2
    assert all(t.status == "FILLED" and t.exit_date == "20240103" for t in trades)
    # 等分资金后两笔的净收益率应完全一致
    assert trades[0].net_return == pytest.approx(trades[1].net_return)