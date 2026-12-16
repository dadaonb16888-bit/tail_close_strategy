"""尾盘因子测试（合成数据，仅验证计算逻辑与防未来函数）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.data.tail_slice import extract_tail_slice
from tail_close.factors.tail_factors import FACTOR_COLUMNS, compute_tail_factors

pytestmark = pytest.mark.synthetic


@pytest.fixture(scope="module")
def tail(synthetic_minute_day):
    return extract_tail_slice(synthetic_minute_day)


def test_factor_columns_complete(tail):
    f = compute_tail_factors(tail, "14:30")
    assert list(f.columns) == FACTOR_COLUMNS
    assert set(f.index) == {"000001.SZ", "600519.SH"}
    # 除 rel_volume（无 prev_daily）外都应能算出来
    assert f.drop(columns=["rel_volume"]).notna().all().all()


def test_ret_5_value(tail):
    f = compute_tail_factors(tail, "14:30")
    # 000001.SZ 每根 bar 涨 0.02%，14:30 与 14:25 之间是 5 步
    expected = (1.0002 ** 5) - 1
    assert f.loc["000001.SZ", "ret_5"] == pytest.approx(expected, rel=1e-9)
    assert f.loc["600519.SH", "ret_5"] == pytest.approx(0.0, abs=1e-12)


def test_no_lookahead(tail):
    """把 cutoff 之后的 bar 全部删掉，因子必须一模一样。"""
    cutoff = "14:30"
    full = compute_tail_factors(tail, cutoff)
    truncated = tail[tail["timestamp"].dt.strftime("%H:%M") <= cutoff]
    part = compute_tail_factors(truncated, cutoff)
    pd.testing.assert_frame_equal(full.sort_index(), part.sort_index())


def test_rel_volume_with_prev_daily(tail):
    prev = pd.DataFrame(
        {"volume": [241_000_000.0, 24_100_000.0], "amount": [1e9, 1e9]},
        index=["000001.SZ", "600519.SH"],
    )
    f = compute_tail_factors(tail, "14:30", prev_daily=prev)
    # 000001.SZ: 窗口 11 根 bar 全部是 1,000,000 量 → 11,000,000；期望 241,000,000/241*11 = 11,000,000
    assert f.loc["000001.SZ", "rel_volume"] == pytest.approx(1.0, rel=1e-6)


def test_cutoff_before_first_visible_bar_gives_nan(tail):
    f = compute_tail_factors(tail, "14:00")
    assert f.empty or f.isna().all().all()