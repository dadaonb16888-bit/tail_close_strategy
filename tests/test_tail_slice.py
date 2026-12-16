"""尾盘切片逻辑测试（合成数据，仅验证代码路径，不代表任何行情结论）。"""
from __future__ import annotations

import pytest

from tail_close.data.tail_slice import (
    TAIL_SLICE_LABELS,
    extract_tail_slice,
    slice_quality,
)

pytestmark = pytest.mark.synthetic


def test_slice_labels_grid():
    assert len(TAIL_SLICE_LABELS) == 41
    assert TAIL_SLICE_LABELS[0] == "14:20"
    assert TAIL_SLICE_LABELS[-1] == "15:00"
    # 三根收盘竞价必须在切片内，但 14:58/14:59 不参与连续竞价
    assert TAIL_SLICE_LABELS[-3:] == ("14:58", "14:59", "15:00")
    assert "14:59" in TAIL_SLICE_LABELS
    assert "14:57" in TAIL_SLICE_LABELS


def test_extract_tail_slice_filters_bse_and_window(synthetic_minute_day):
    tail = extract_tail_slice(synthetic_minute_day)
    ids = set(tail["security_id"])
    assert "920000.BJ" not in ids  # 北交所必须被剔除
    assert ids == {"000001.SZ", "600519.SH"}
    assert len(tail) == 41 * 2

    clocks = tail["timestamp"].dt.strftime("%H:%M")
    assert clocks.min() == "14:20" and clocks.max() == "15:00"
    assert tail["security_id"].nunique() == 2


def test_slice_quality_counts_complete(synthetic_minute_day):
    tail = extract_tail_slice(synthetic_minute_day)
    q = slice_quality(synthetic_minute_day, tail)
    assert q["expected_bars"] == 41
    assert q["complete"] == 2
    assert q["incomplete"] == 0


def test_extract_tail_slice_custom_start(synthetic_minute_day):
    tail = extract_tail_slice(synthetic_minute_day, start="14:30")
    # 14:30..14:57 = 28 根 + 3 根竞价 = 31 根
    assert tail.groupby("security_id").size().unique().tolist() == [31]