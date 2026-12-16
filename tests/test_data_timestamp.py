"""真实数据测试：分钟 bar 时间戳口径与收盘集合竞价（需要离线数据；缺数据自动 skip）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.data.quality import auction_profile, check_bars_per_security, check_duplicate_keys
from tail_close.data.sessions import (
    BarTimestampConvention,
    bar_interval,
    board_of,
    closing_auction_labels,
    expected_time_labels,
    phase_of,
    SessionPhase,
)

pytestmark = pytest.mark.live

SAMPLE_DAYS = [("20240102", 2024), ("20240603", 2024), ("20230103", 2023)]


def _norm_ids(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [c.lower() for c in out.columns]
    for cand in ("ts_code", "code", "symbol"):
        if "security_id" not in out.columns and cand in out.columns:
            out = out.rename(columns={cand: "security_id"})
    return out


@pytest.mark.parametrize("day,year", SAMPLE_DAYS)
def test_minute_day_bar_count_and_grid(dataset, day, year):
    df = _norm_ids(dataset.load_minute_day(day, year))
    r = check_bars_per_security(df, expected=241)
    assert r.status == "PASS", r.notes
    assert check_duplicate_keys(df).status == "PASS"

    sid = df["security_id"].iloc[0]
    labels = df.loc[df["security_id"] == sid, "timestamp"].dt.strftime("%H:%M").tolist()
    expected = [t.strftime("%H:%M") for t in expected_time_labels(board_of(sid))]
    assert labels == expected
    assert "13:00" not in labels and "13:01" in labels
    assert labels[0] == "09:30" and labels[-1] == "15:00"


def test_timestamp_is_interval_end(dataset):
    """13:01 存在、13:00 不存在 → 标签 = 区间结束。"""
    df = _norm_ids(dataset.load_minute_day("20240102", 2024))
    labels = set(df["timestamp"].dt.strftime("%H:%M").unique())
    assert "13:01" in labels and "13:00" not in labels
    iv = bar_interval("2024-01-02 14:30", BarTimestampConvention.INTERVAL_END)
    assert iv.start.strftime("%H:%M") == "14:29" and iv.end.strftime("%H:%M") == "14:30"
    with pytest.raises(ValueError):
        bar_interval("2024-01-02 14:30", BarTimestampConvention.UNKNOWN)


def test_phase_classification():
    assert phase_of("2024-01-02 09:30") is SessionPhase.OPEN_AUCTION
    assert phase_of("2024-01-02 14:30") is SessionPhase.AFTERNOON_CONTINUOUS
    assert phase_of("2024-01-02 14:59") is SessionPhase.CLOSING_AUCTION
    assert phase_of("2024-01-02 15:00") is SessionPhase.CLOSING_AUCTION
    assert phase_of("2024-01-02 15:01") is SessionPhase.POST_CLOSE


def test_closing_auction_behavior_after_2018(dataset):
    """2018-08-20 起：14:59 全市场零成交；15:00 为集合竞价撮合结果。"""
    df = _norm_ids(dataset.load_minute_day("20240102", 2024))
    prof = auction_profile(df, ("14:57", "14:58", "14:59", "15:00"))
    assert prof["14:59"]["nonzero"] == 0, prof
    assert prof["14:57"]["nonzero"] > 0
    assert prof["15:00"]["nonzero"] > 0
    # 2018-08-20 之前没有收盘集合竞价标签
    assert closing_auction_labels("2015-07-08") == []
    assert len(closing_auction_labels("2024-01-02")) == 3


def test_0930_bar_is_not_pure_auction(dataset):
    """09:30 bar 只在部分股票上 O=H=L=C，因此不能当竞价单一价使用。"""
    df = _norm_ids(dataset.load_minute_day("20240102", 2024))
    b = df[df["timestamp"].dt.strftime("%H:%M") == "09:30"]
    flat = ((b["open"] == b["high"]) & (b["high"] == b["low"]) & (b["low"] == b["close"])).mean()
    assert flat < 1.0, "若全部 O=H=L=C，需重新确认 09:30 bar 口径"