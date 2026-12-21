"""公司行为（复权因子）统一口径：面板、账本共用同一套有效性判断。

规则：
- 两端复权因子都有效（非空且 > 0）→ 可计算复权比例 `exit_adj / entry_adj`；
- 任一端缺失或非正 → 不得静默补 1.0，必须隔离并记录异常；
- 调用方完全未提供复权数据（两端均为 None / 列不存在）→ 明确标记 `not_provided`，
  仅在无公司行为数据的旧接口/合成测试中保持原始价格口径。
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

VALID = "valid"
NOT_PROVIDED = "not_provided"
ENTRY_INVALID = "entry_missing_or_invalid"
EXIT_INVALID = "exit_missing_or_invalid"
BOTH_INVALID = "both_missing_or_invalid"


def is_valid_adj(value: Any) -> bool:
    """复权因子是否有效：非空、有限且严格为正。"""
    if value is None:
        return False
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(v) and v > 0


def adjustment_status(entry: Any, exit_: Any) -> str:
    """单笔公司行为状态。任一端缺失/非正绝不回退为 1.0。"""
    if entry is None and exit_ is None:
        return NOT_PROVIDED
    e_ok = is_valid_adj(entry)
    x_ok = is_valid_adj(exit_)
    if e_ok and x_ok:
        return VALID
    if not e_ok and not x_ok:
        return BOTH_INVALID
    return ENTRY_INVALID if not e_ok else EXIT_INVALID


def adjustment_ratio(entry: Any, exit_: Any) -> float:
    """返回复权比例；仅 `valid` 给数值，`not_provided` 给 1.0，其余给 NaN。"""
    status = adjustment_status(entry, exit_)
    if status == VALID:
        return float(exit_) / float(entry)
    if status == NOT_PROVIDED:
        return 1.0
    return float("nan")


def panel_adjustment_columns(
    adj_in: pd.Series | None,
    adj_out: pd.Series | None,
    index: pd.Index,
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """面板批量口径：返回 (ratio, adj_valid, adj_status)。

    如果两端列都完全缺失（旧数据无复权字段），返回 ratio=1.0、adj_valid=True、
    adj_status='not_provided'；只要提供了任一端列，就按逐行有效性严格判断，
    无效行的 ratio 为 NaN（前向收益随之为 NaN，不得静默补 1）。
    """
    if adj_in is None and adj_out is None:
        return (
            pd.Series(1.0, index=index, dtype="float64"),
            pd.Series(True, index=index, dtype=bool),
            pd.Series(NOT_PROVIDED, index=index, dtype=object),
        )
    a = pd.to_numeric(adj_in.reindex(index), errors="coerce") if adj_in is not None else pd.Series(np.nan, index=index)
    b = pd.to_numeric(adj_out.reindex(index), errors="coerce") if adj_out is not None else pd.Series(np.nan, index=index)
    a_ok = a.notna() & np.isfinite(a) & (a > 0)
    b_ok = b.notna() & np.isfinite(b) & (b > 0)
    valid = a_ok & b_ok
    ratio = (b / a).where(valid, np.nan)
    status = pd.Series(np.where(valid, VALID, ""), index=index, dtype=object)
    status[(~a_ok) & (~b_ok)] = BOTH_INVALID
    status[(~a_ok) & b_ok] = ENTRY_INVALID
    status[a_ok & (~b_ok)] = EXIT_INVALID
    return ratio.astype("float64"), valid, status
