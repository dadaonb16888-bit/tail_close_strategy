"""上市/退市日期表：从日线覆盖情况推断每只股票的首个与最后一个出现日。

说明（如实记录局限）：
- 这是「数据里能看到的第一天 / 最后一天」，不是交易所公告的上市日 / 退市日；
- 用它回答两个问题：① 某日某股是否属于「上市不足 N 个交易日的新股」；② 回测期间消失的股票
  （退市或长期停牌）不会被人为续命 —— 日线缺失即自然无法交易。

输出：{out_dir}/listing.parquet  列：security_id, first_date, last_date, n_days
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


def build_listing_table(day_iter) -> pd.DataFrame:
    """day_iter: 可迭代的 (trade_date, security_ids)；返回 index=security_id 之前先 reset。"""
    first: dict[str, str] = {}
    last: dict[str, str] = {}
    count: dict[str, int] = {}
    for day, ids in day_iter:
        day = str(day)
        for sid in pd.unique(pd.Series(list(ids), dtype=object).astype(str)):
            if sid not in first:
                first[sid] = day
            last[sid] = day
            count[sid] = count.get(sid, 0) + 1
    out = pd.DataFrame(
        {
            "security_id": list(first.keys()),
            "first_date": [first[s] for s in first],
            "last_date": [last[s] for s in first],
            "n_days": [count[s] for s in first],
        }
    )
    return out.sort_values("security_id").reset_index(drop=True)


def save_listing_table(table: pd.DataFrame, out_dir: Path) -> str:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "listing.parquet"
    table.to_parquet(path, index=False)
    return str(path)


def load_listing_table(out_dir: Path) -> pd.DataFrame:
    return pd.read_parquet(Path(out_dir) / "listing.parquet")


def new_listing_mask(
    listing: pd.DataFrame,
    calendar: list[str],
    trade_date: str,
    min_days: int,
) -> pd.Series:
    """上市不足 min_days 个交易日的股票 → True。index=security_id。

    - first_date 不在 calendar 中时，使用自然工作日差估算，避免把跨窗老股误判为新股；
    - first_date 缺失或晚于 trade_date → 按新股处理（保守）。
    """
    pos = {d: i for i, d in enumerate(calendar)}
    today = pos.get(str(trade_date))
    today_ts = pd.to_datetime(str(trade_date), format="%Y%m%d", errors="coerce")
    rows = {}
    for sid, first in zip(listing["security_id"].astype(str), listing["first_date"].astype(str)):
        p = pos.get(first)
        if today is not None and p is not None:
            rows[sid] = (today - p) < min_days
            continue
        first_ts = pd.to_datetime(first, format="%Y%m%d", errors="coerce")
        if pd.isna(first_ts) or pd.isna(today_ts) or first_ts > today_ts:
            rows[sid] = True
        else:
            elapsed = int(np.busday_count(first_ts.date(), today_ts.date()))
            rows[sid] = elapsed < min_days
    return pd.Series(rows, dtype=bool)