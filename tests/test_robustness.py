"""Phase 4 稳健性工具测试（合成数据）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.analysis.robustness import by_year, cost_scenario, ic_direction_consistency

pytestmark = pytest.mark.synthetic


def test_by_year_and_consistency():
    ic = pd.DataFrame(
        {"f": [0.1, 0.2, 0.05, 0.15, -0.02, 0.01]},
        index=["2022-01-04", "2022-01-05", "2023-01-03", "2023-01-04", "2024-01-02", "2024-01-03"],
    )
    y = by_year(ic)
    assert y.loc["2022", "f"] == pytest.approx(0.15)
    assert y.loc["2024", "f"] == pytest.approx(-0.005)
    # 全样本均值 > 0，2024 为负 → 3 年中 2 年同向
    assert ic_direction_consistency(ic).loc["f"] == pytest.approx(2 / 3)


def test_cost_scenario():
    trades = pd.DataFrame(
        {
            "status": ["FILLED", "FILLED", "SKIP_LIMIT_UP"],
            "gross_return": [0.010, 0.006, None],
            "net_return": [0.007, 0.003, None],
        }
    )
    s = cost_scenario(trades, multipliers=(0, 1, 2))
    assert s.loc[0.0, "mean_net"] == pytest.approx((0.010 + 0.006) / 2)
    assert s.loc[1.0, "mean_net"] == pytest.approx((0.007 + 0.003) / 2)
    assert s.loc[2.0, "mean_net"] == pytest.approx(((0.010 - 2 * 0.003) + (0.006 - 2 * 0.003)) / 2)