"""E02/E03/E05 逻辑测试：形态/量价分组与预登记组合打分。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.analysis.baselines import PORTFOLIOS, score_portfolio
from tail_close.analysis.patterns import pattern_summary, volume_price_summary

pytestmark = pytest.mark.synthetic


def _panel(days: int = 6) -> pd.DataFrame:
    rows = []
    for d in range(days):
        day = f"2024010{d + 1}"
        # 3 只股票：A/B 回踩企稳，C 跌破；收益固定便于手算
        rows += [
            {"trade_date": day, "security_id": "A", "tradable": True, "vwap_pattern": "回踩企稳",
             "close_vs_vwap_full": 0.02, "fwd_ret": 0.03, "amount_accel_5_20": 2.0,
             "ret_20_fixed": 0.01, "ret_5": 0.01, "day_ret": 0.01, "vol_accel": 0.5, "close_vs_vwap": 0.02,
             "volatility_60": 0.004, "volatility": 0.004},
            {"trade_date": day, "security_id": "B", "tradable": True, "vwap_pattern": "回踩企稳",
             "close_vs_vwap_full": 0.01, "fwd_ret": 0.01, "amount_accel_5_20": 1.0,
             "ret_20_fixed": -0.01, "ret_5": 0.02, "day_ret": 0.02, "vol_accel": -0.5, "close_vs_vwap": 0.01,
             "volatility_60": 0.01, "volatility": 0.01},
            {"trade_date": day, "security_id": "C", "tradable": True, "vwap_pattern": "跌破",
             "close_vs_vwap_full": -0.02, "fwd_ret": -0.04, "amount_accel_5_20": 0.1,
             "ret_20_fixed": -0.03, "ret_5": -0.01, "day_ret": -0.02, "vol_accel": -0.1, "close_vs_vwap": -0.02,
             "volatility_60": 0.02, "volatility": 0.02},
            {"trade_date": day, "security_id": "D", "tradable": False, "vwap_pattern": "跌破",
             "close_vs_vwap_full": -0.02, "fwd_ret": 0.99, "amount_accel_5_20": 5.0,
             "ret_20_fixed": 0.50, "ret_5": 0.01, "day_ret": 0.01, "vol_accel": 0.5, "close_vs_vwap": 0.02,
             "volatility_60": 0.004, "volatility": 0.004},
        ]
    return pd.DataFrame(rows)


def test_pattern_summary_matches_hand_calculation():
    daily, summary = pattern_summary(_panel())
    assert set(daily["vwap_pattern"]) == {"回踩企稳", "跌破"}
    # day1 池均值 = (0.03+0.01-0.04)/3 = 0
    d1 = daily[daily["trade_date"] == "20240101"].set_index("vwap_pattern")
    assert d1.loc["回踩企稳", "mean_ret"] == pytest.approx(0.02)
    assert d1.loc["回踩企稳", "excess"] == pytest.approx(0.02)
    assert d1.loc["跌破", "excess"] == pytest.approx(-0.04)
    s = summary.set_index("vwap_pattern")
    assert s.loc["回踩企稳", "n_days"] == 6
    assert s.loc["回踩企稳", "avg_n"] == pytest.approx(2.0)
    assert s.loc["回踩企稳", "mean_excess"] == pytest.approx(0.02)
    # 不可交易样本 D 不得进入统计
    assert s["avg_n"].sum() == pytest.approx(3.0)


def test_volume_price_quadrants_use_daily_median_and_ignore_untradable():
    daily, summary = volume_price_summary(_panel())
    assert len(daily) == 12  # 6 天 × 2 个实际出现的象限
    d1 = daily[daily["trade_date"] == "20240101"].set_index("cell")
    # 中位数=1.0，A(2.0) 放量，B(1.0) 缩量、C(0.1) 缩量；B/C 同日同属缩量
    assert d1.loc["放量上涨", "n"] == 1 and d1.loc["放量上涨", "mean_ret"] == pytest.approx(0.03)
    assert d1.loc["缩量下跌", "n"] == 2
    assert d1.loc["缩量下跌", "mean_ret"] == pytest.approx((0.01 - 0.04) / 2)
    assert "放量下跌" not in d1.index
    assert "mean_excess" in summary.columns


def test_baseline_scores_respect_eligibility_and_direction():
    panel = _panel(1)
    factors = panel.set_index("security_id")
    eligible = factors["tradable"]
    mom = score_portfolio("simple_momentum", factors, None, eligible, "20240101")
    assert np.isnan(mom["D"])  # 不可交易池不评分
    assert mom["A"] > mom["B"] > mom["C"]
    lowvol = score_portfolio("low_volatility", factors, None, eligible, "20240101")
    assert lowvol["A"] > lowvol["C"]  # 低波动得分更高
    pull = score_portfolio("vwap_pullback", factors, None, eligible, "20240101")
    assert np.isnan(pull["C"]) and pull["A"] > pull["B"]
    volpx = score_portfolio("volume_price", factors, None, eligible, "20240101")
    assert volpx["A"] > volpx["C"]
    rnd1 = score_portfolio("random_pool", factors, None, eligible, "20240101")
    rnd2 = score_portfolio("random_pool", factors, None, eligible, "20240101")
    rnd3 = score_portfolio("random_pool", factors, None, eligible, "20240201")
    assert rnd1.equals(rnd2) and not rnd1.equals(rnd3)  # 同参数可复现，跨日不同
    assert len({p.name for p in PORTFOLIOS}) == len(PORTFOLIOS)


def test_legacy_portfolios_use_registered_weights():
    factors = _panel(1).set_index("security_id")
    eligible = factors["tradable"]
    s1 = score_portfolio("s1_legacy", None, factors, eligible, "20240101")
    r1 = score_portfolio("r1_legacy", None, factors, eligible, "20240101")
    assert s1["A"] > s1["B"] > s1["C"]  # S1 正向动量/量能/VWAP
    assert r1["A"] > r1["C"]  # R1 负波动：A 低波动得分高于 C
    assert np.isnan(s1["D"])
