"""交易时段、板块与 bar 标签网格。

本模块是"口径"的唯一来源，所有下游都从这里取时间语义，不许各自硬编码。

## 已实测确认的口径（见 docs/DATA_AUDIT.md）
- **标签 = 区间结束**：13:01 存在、13:00 不存在 → 13:01 代表 [13:00, 13:01)。
- 沪深每日 **241 根**：09:30（开盘竞价合并 bar）+ 09:31-11:30（120）+ 13:01-15:00（120）。
- 北交所每日 **271 根**，但**北交所在本项目范围外**，不允许进入任何股票池。
- 收盘集合竞价：2018-08-20 起，14:58/14:59/15:00 三根；14:59 全市场零成交，
  14:58 仅沪市有零星成交，15:00 为集合竞价撮合结果。
- 盘后固定价格交易：沪深 2026-07-06 起；数据止于 2026-04-10，**无数据，不可回测**。
- 09:30 bar 不是竞价单一价（仅 43.65% 的股票 O=H=L=C），**不得当竞价成交价用**。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum

import pandas as pd

# ---------------------------------------------------------------- 板块


class Board(str, Enum):
    SH_MAIN = "主板沪"
    SZ_MAIN = "主板深"
    CHINEXT = "创业板"
    STAR = "科创板"
    BSE = "北交所"
    OTHER = "其他"


# 研究范围：仅沪深两市。北交所明确排除。
IN_SCOPE_BOARDS: tuple[Board, ...] = (
    Board.SH_MAIN,
    Board.SZ_MAIN,
    Board.CHINEXT,
    Board.STAR,
)


class BarTimestampConvention(str, Enum):
    INTERVAL_END = "interval_end"
    INTERVAL_START = "interval_start"
    UNKNOWN = "unknown"


class SessionPhase(str, Enum):
    OPEN_AUCTION = "open_auction"
    MORNING_CONTINUOUS = "morning_continuous"
    AFTERNOON_CONTINUOUS = "afternoon_continuous"
    CLOSING_AUCTION = "closing_auction"
    POST_CLOSE = "post_close"
    OUT_OF_SESSION = "out_of_session"


# ---------------------------------------------------------------- 常量

OPEN_AUCTION_LABEL = time(9, 30)
MORNING_FIRST_LABEL = time(9, 31)
MORNING_LAST_LABEL = time(11, 30)
AFTERNOON_FIRST_LABEL = time(13, 1)
AFTERNOON_LAST_LABEL = time(14, 57)
CLOSING_AUCTION_LABELS: tuple[time, ...] = (time(14, 58), time(14, 59), time(15, 0))
POST_CLOSE_LABELS: tuple[time, ...] = tuple(
    (datetime(2000, 1, 1, 15, 1) + timedelta(minutes=i)).time() for i in range(30)
)  # 15:01 - 15:30（北交所；本项目不用，仅作识别）

BARS_WITH_AUCTION_SSE_SZSE = 241
BARS_WITH_AUCTION_BSE = 271

CLOSING_AUCTION_EFFECTIVE_DATE = date(2018, 8, 20)
POST_CLOSE_A_SHARE_EFFECTIVE_DATE = date(2026, 7, 6)  # 沪深 15:05-15:30


def _minute_range(start: time, end: time) -> list[time]:
    """闭区间，步长 1 分钟。"""
    out = []
    cur = datetime.combine(date(2000, 1, 1), start)
    stop = datetime.combine(date(2000, 1, 1), end)
    while cur <= stop:
        out.append(cur.time())
        cur += timedelta(minutes=1)
    return out


MORNING_LABELS: list[time] = _minute_range(MORNING_FIRST_LABEL, MORNING_LAST_LABEL)  # 09:31-11:30
AFTERNOON_LABELS: list[time] = _minute_range(AFTERNOON_FIRST_LABEL, AFTERNOON_LAST_LABEL)  # 13:01-14:57
CONTINUOUS_LABELS: list[time] = MORNING_LABELS + AFTERNOON_LABELS


# ---------------------------------------------------------------- 板块归属

_SH_MAIN_PREFIXES = ("600", "601", "603", "605")
_SZ_MAIN_PREFIXES = ("000", "001", "002", "003")
_CHINEXT_PREFIXES = ("300", "301")
_STAR_PREFIXES = ("688", "689")


def board_of(security_id: str) -> Board:
    """由证券代码判定板块。无法识别的返回 OTHER。"""
    if not security_id:
        return Board.OTHER
    code = str(security_id).split(".")[0].strip()
    if str(security_id).upper().endswith(".BJ"):
        return Board.BSE
    if code.startswith(_SH_MAIN_PREFIXES):
        return Board.SH_MAIN
    if code.startswith(_SZ_MAIN_PREFIXES):
        return Board.SZ_MAIN
    if code.startswith(_CHINEXT_PREFIXES):
        return Board.CHINEXT
    if code.startswith(_STAR_PREFIXES):
        return Board.STAR
    if code.startswith(("920", "430", "83", "87", "88")):
        return Board.BSE
    return Board.OTHER


def in_scope(security_id: str) -> bool:
    """是否属于研究范围（沪深 A 股）。北交所与无法识别的代码一律排除。"""
    return board_of(security_id) in IN_SCOPE_BOARDS


# ---------------------------------------------------------------- 时段


def phase_of(ts) -> SessionPhase:
    """给定 bar 标签时刻（INTERVAL_END 口径），返回其所属时段。"""
    t = pd.Timestamp(ts).time()
    if t == OPEN_AUCTION_LABEL:
        return SessionPhase.OPEN_AUCTION
    if MORNING_FIRST_LABEL <= t <= MORNING_LAST_LABEL:
        return SessionPhase.MORNING_CONTINUOUS
    if AFTERNOON_FIRST_LABEL <= t <= AFTERNOON_LAST_LABEL:
        return SessionPhase.AFTERNOON_CONTINUOUS
    if t in CLOSING_AUCTION_LABELS:
        return SessionPhase.CLOSING_AUCTION
    if t > CLOSING_AUCTION_LABELS[-1] and t <= time(15, 30):
        return SessionPhase.POST_CLOSE
    return SessionPhase.OUT_OF_SESSION


def is_tradable_continuous(ts) -> bool:
    return phase_of(ts) in (
        SessionPhase.MORNING_CONTINUOUS,
        SessionPhase.AFTERNOON_CONTINUOUS,
    )


@dataclass(frozen=True)
class BarInterval:
    start: pd.Timestamp
    end: pd.Timestamp
    phase: SessionPhase


def bar_interval(ts, convention: BarTimestampConvention = BarTimestampConvention.INTERVAL_END) -> BarInterval:
    """把 bar 标签还原成它所覆盖的实际区间。口径未知必须报错。"""
    if convention is BarTimestampConvention.UNKNOWN:
        raise ValueError("bar 时间戳口径未知，禁止猜测；必须先确认口径再使用")
    ts = pd.Timestamp(ts)
    if convention is BarTimestampConvention.INTERVAL_END:
        return BarInterval(ts - pd.Timedelta(minutes=1), ts, phase_of(ts))
    return BarInterval(ts, ts + pd.Timedelta(minutes=1), phase_of(ts))


# ---------------------------------------------------------------- 标签网格


def expected_time_labels(board: Board) -> list[time]:
    """某一板块当日应有的全部 bar 标签时刻（仅沪深）。"""
    if board not in IN_SCOPE_BOARDS:
        raise ValueError(f"{board.value} 不在本项目研究范围内（仅沪深 A 股）")
    return [OPEN_AUCTION_LABEL] + list(CONTINUOUS_LABELS) + list(CLOSING_AUCTION_LABELS)


def expected_bar_count(board: Board) -> int:
    return len(expected_time_labels(board))


def regular_labels() -> list[time]:
    """连续竞价分钟标签（09:31-11:30、13:01-14:57），不含竞价与收盘。"""
    return list(CONTINUOUS_LABELS)


def auction_label() -> time:
    """开盘竞价合并 bar 的标签（09:30）。注意：该 bar 不是纯竞价单一价。"""
    return OPEN_AUCTION_LABEL


def closing_auction_labels(day: date | str | None = None) -> list[time]:
    """收盘集合竞价相关的三个标签。制度生效前（2018-08-20 之前）返回空列表。"""
    if day is not None:
        d = pd.Timestamp(day).date()
        if d < CLOSING_AUCTION_EFFECTIVE_DATE:
            return []
    return list(CLOSING_AUCTION_LABELS)


def post_close_labels() -> list[time]:
    """北交所盘后固定价格时段占位标签（15:01-15:30）。本项目不使用。"""
    return list(POST_CLOSE_LABELS)


def tail_window_labels(day: date | str | None = None, minutes: int = 20) -> list[time]:
    """尾盘窗口：以 14:57 为最后一根，向前取 minutes 根连续竞价标签。

    默认 20 根 → 14:38 ~ 14:57。绝不包含 14:58/14:59/15:00 的集合竞价。
    """
    if minutes <= 0:
        raise ValueError("minutes 必须为正")
    pool = list(CONTINUOUS_LABELS)
    if minutes > len(pool):
        raise ValueError(f"minutes={minutes} 超过当日连续竞价 bar 数 {len(pool)}")
    return pool[-minutes:]


def signal_cutoff_labels(signal_time: time | str, day: date | str | None = None) -> list[time]:
    """截至信号时点（含）为止当日可观测的连续竞价标签。

    S1=14:30 / S2=14:45 / S3=14:55。信号时必须只用 <= signal_time 的 bar，
    因此返回的最后一根就是信号时点本身，后面（14:58 之后）不可见。
    """
    if isinstance(signal_time, str):
        signal_time = time.fromisoformat(signal_time)
    pool = [t for t in CONTINUOUS_LABELS if t <= signal_time]
    if not pool:
        raise ValueError(f"signal_time {signal_time} 早于当日第一根连续竞价 bar")
    return pool