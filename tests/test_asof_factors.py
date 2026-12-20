"""R10 as-of 因子测试：固定时间窗口、全天累计口径、截止时点不变性。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.data.sessions import Board, expected_time_labels
from tail_close.factors.asof_factors import (
    ASOF_FACTOR_COLUMNS,
    classify_vwap_patterns,
    compute_asof_factors,
)

pytestmark = pytest.mark.synthetic


def _day_frame(sid: str = "000001.SZ") -> pd.DataFrame:
    labels = expected_time_labels(Board.SZ_MAIN)
    n = len(labels)
    close = 10.0 + np.arange(n) * 0.01
    return pd.DataFrame({
        "timestamp": [pd.Timestamp("20240102 " + str(t)) for t in labels],
        "security_id": sid,
        "open": close, "high": close + 0.01, "low": close - 0.01,
        "close": close, "volume": 100.0, "amount": 100.0 * close, "pre_close": 10.0,
    })


def test_asof_columns_and_fixed_lookback():
    df = _day_frame()
    f = compute_asof_factors(df, "14:30")
    assert list(f.columns) == ASOF_FACTOR_COLUMNS + ["vwap_pattern"]
    # 14:30 收盘 12.10，14:25 收盘 12.05
    assert f.loc["000001.SZ", "ret_5_fixed"] == pytest.approx(12.10 / 12.05 - 1.0)
    assert f.loc["000001.SZ", "ret_60_fixed"] == pytest.approx(12.10 / 11.50 - 1.0)
    assert f.loc["000001.SZ", "vwap_full"] > 0
    assert 0 < f.loc["000001.SZ", "above_vwap_share_60"] <= 1
    assert 0 < f.loc["000001.SZ", "apl10_asof"] < f.loc["000001.SZ", "apl20_asof"] < 1
    assert np.isfinite(f.loc["000001.SZ", "volatility_20"])


def test_fixed_lookback_uses_time_not_row_count():
    df = _day_frame()
    # 删除 14:25 这一根，固定 5 分钟回看应落到 14:24，而不是行号倒数第 6 根
    drop_ts = pd.Timestamp("20240102 14:25:00")
    df = df[df["timestamp"] != drop_ts].reset_index(drop=True)
    f = compute_asof_factors(df, "14:30")
    # idx(14:30)=210, idx(14:24)=204 → 10 + 204*0.01 = 12.04
    assert f.loc["000001.SZ", "ret_5_fixed"] == pytest.approx(12.10 / 12.04 - 1.0)


def test_cutoff_invariance_to_future_bars():
    df = _day_frame()
    before = compute_asof_factors(df, "14:30")
    future = df.copy()
    mask = future["timestamp"].dt.strftime("%H:%M") > "14:30"
    future.loc[mask, ["close", "high", "low", "volume", "amount"]] *= 5
    after = compute_asof_factors(future, "14:30")
    pd.testing.assert_frame_equal(before, after)


def test_prev_20d_average_volume_used_for_rel_volume():
    df = _day_frame()
    prev = pd.DataFrame({"avg_volume_20": [241.0 * 100]}, index=["000001.SZ"])
    f = compute_asof_factors(df, "14:30", prev_daily=prev)
    assert f.loc["000001.SZ", "rel_volume_asof"] == pytest.approx(1.0)


def test_vwap_patterns():
    out = pd.DataFrame({
        "close_vs_vwap_full": [0.02, 0.02, 0.02, 0.02, -0.01],
        "above_vwap_share_60": [0.9, 0.6, 0.3, 0.4, 0.9],
        "vwap_slope_20": [0.01, -0.01, 0.01, 0.01, 0.01],
        "ret_5_fixed": [0.0, 0.01, 0.01, -0.01, 0.0],
        "ret_20_fixed": [0.0, 0.0, 0.01, 0.02, 0.0],
    })
    p = classify_vwap_patterns(out)
    assert list(p) == ["持续走强", "回踩企稳", "突破", "突破", "跌破"]