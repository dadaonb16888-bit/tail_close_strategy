"""统计检验与绩效指标测试（合成数据，仅验证公式）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.analysis.stats import bootstrap_ci, newey_west_t, welch_t
from tail_close.backtest.metrics import (
    daily_portfolio_returns,
    equity_curve,
    max_drawdown,
    performance_stats,
)

pytestmark = pytest.mark.synthetic


def test_bootstrap_ci_constant_series():
    r = bootstrap_ci(np.full(50, 0.01), n_boot=200, block=1, seed=1)
    assert r["mean"] == pytest.approx(0.01)
    assert r["lo"] == pytest.approx(0.01, abs=1e-12)
    assert r["hi"] == pytest.approx(0.01, abs=1e-12)
    r2 = bootstrap_ci(np.full(50, 0.01), n_boot=200, block=5, seed=1)
    assert r2["lo"] == pytest.approx(r2["hi"])


def test_welch_t_zero_for_identical_samples():
    a = np.array([1.0, 2.0, 3.0, 4.0])
    r = welch_t(a, a)
    assert r["t"] == pytest.approx(0.0)


def test_newey_west_t_close_to_naive_for_iid():
    rng = np.random.default_rng(2)
    x = rng.normal(0.001, 0.01, size=500)
    r = newey_west_t(x)
    naive = x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))
    assert r["t"] == pytest.approx(naive, rel=0.25)


def test_equity_and_drawdown():
    r = pd.Series([0.10, -0.20, 0.05])
    eq = equity_curve(r)
    assert eq.iloc[-1] == pytest.approx(1.10 * 0.80 * 1.05)
    assert max_drawdown(eq) == pytest.approx(0.88 / 1.10 - 1.0)


def test_performance_stats_formulas():
    r = pd.Series([0.01] * 242)
    s = performance_stats(r, periods_per_year=242)
    assert s["n_days"] == 242
    assert s["total_return"] == pytest.approx(1.01**242 - 1, rel=1e-9)
    assert s["annualized_return"] == pytest.approx(1.01**242 - 1, rel=1e-6)
    assert s["annualized_vol"] == pytest.approx(0.0, abs=1e-12)
    assert s["max_drawdown"] == pytest.approx(0.0)
    assert np.isnan(s["sharpe"])


def test_daily_portfolio_returns_equal_weight():
    trades = pd.DataFrame(
        {
            "trade_date": ["d1", "d1", "d2", "d2"],
            "status": ["FILLED", "FILLED", "FILLED", "SKIP_LIMIT_UP"],
            "net_return": [0.02, 0.04, -0.01, np.nan],
        }
    )
    r = daily_portfolio_returns(trades)
    assert r.loc["d1"] == pytest.approx(0.03)
    assert r.loc["d2"] == pytest.approx(-0.01)
    assert len(r) == 2