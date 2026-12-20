"""尾盘切片：从 1 分钟数据中只保留当日 14:20-15:00 的 41 根 bar，按年分区落盘。

为什么切片：
- 全量 1 分钟 ≈ 48 亿行 / 470-650 GB，全量驻留不可行；
- 尾盘策略只用到 14:20 之后的数据，切片后行数降至约 1/6（约 8 亿行、40-60 GB）。

口径约束（来自 sessions.py）：
- 标签 = 区间结束；14:30 的 bar 覆盖 [14:29, 14:30)，14:57 覆盖 [14:56, 14:57)；
- 14:58 / 14:59 属收盘集合竞价（2018-08-20 起），15:00 是竞价撮合结果；
- 切片含 14:58 / 14:59 / 15:00 三根，但下游因子必须在截止时点（S1=14:30 等）
  严格只用 <= cutoff 的 bar，不得偷看之后的数据。
- 切片从 14:20 起，保证 S1=14:30 时也有 11 根可见 bar。
- 北交所已由 provider 排除（241 根口径）。
"""
from __future__ import annotations

from datetime import time
from pathlib import Path

import pandas as pd

from tail_close.data.sessions import (
    AFTERNOON_LABELS,
    CLOSING_AUCTION_LABELS,
    Board,
    board_of,
)

# 切片起点 14:20：保证 S1=14:30 时也有至少 11 根可见 bar（算 ret_10 / vol_accel 用）。
TAIL_SLICE_START = "14:20"

# 切片覆盖的 41 个标签：14:20 起（含）到 15:00（含）
TAIL_SLICE_LABELS: tuple[str, ...] = tuple(
    [t.strftime("%H:%M") for t in AFTERNOON_LABELS if t >= time(14, 20)]
    + [t.strftime("%H:%M") for t in CLOSING_AUCTION_LABELS]
)

TAIL_SLICE_COLUMNS = [
    "trade_date",
    "timestamp",
    "security_id",
    "board",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "pre_close",
    "pct_chg",
]


def _clock_to_minutes(clock: str) -> int:
    h, m = clock.split(":")
    return int(h) * 60 + int(m)


def _minute_of_day(ts: pd.Series) -> pd.Series:
    return (ts.dt.hour * 60 + ts.dt.minute).astype("int16")


def extract_tail_slice(
    minute_day: pd.DataFrame,
    start: str = TAIL_SLICE_START,
    end: str = "15:00",
    drop_bse: bool = True,
) -> pd.DataFrame:
    """从单日 1 分钟数据抽取尾盘切片。

    - 只保留标签在 [start, end] 的 bar；
    - 保持原顺序（security_id, timestamp）；
    - 不填充、不插值：缺失就是缺失。
    """
    if minute_day.empty:
        return pd.DataFrame(columns=TAIL_SLICE_COLUMNS)

    df = minute_day
    if drop_bse:
        if "board" in df.columns:
            df = df[df["board"] != Board.BSE.value]
        else:
            df = df[df["security_id"].map(lambda s: board_of(s) is not Board.BSE)]

    mins = _minute_of_day(df["timestamp"])
    lo, hi = _clock_to_minutes(start), _clock_to_minutes(end)
    out = df[(mins >= lo) & (mins <= hi)].copy()
    out = out.sort_values(["timestamp", "security_id"]).reset_index(drop=True)

    cols = [c for c in TAIL_SLICE_COLUMNS if c in out.columns]
    return out[cols]


def slice_quality(minute_day: pd.DataFrame, tail: pd.DataFrame) -> dict:
    """切片完整性：每只股票在切片窗口内的 bar 数必须等于期望值（无缺口）。"""
    expected = len(TAIL_SLICE_LABELS)
    counts = tail.groupby("security_id").size()
    return {
        "securities_in_tail": int(counts.size),
        "expected_bars": expected,
        "complete": int((counts == expected).sum()),
        "incomplete": int((counts != expected).sum()),
        "min_bars": int(counts.min()) if len(counts) else 0,
        "max_bars": int(counts.max()) if len(counts) else 0,
    }


def write_tail_slice(tail: pd.DataFrame, out_dir, trade_date: str) -> str:
    """按年分区写入 parquet：{out_dir}/year=YYYY/trade_date=YYYYMMDD.parquet。"""
    from pathlib import Path

    out_dir = Path(out_dir)
    part = out_dir / f"year={trade_date[:4]}"
    part.mkdir(parents=True, exist_ok=True)
    path = part / f"trade_date={trade_date}.parquet"
    tail.to_parquet(path, index=False)
    return str(path)