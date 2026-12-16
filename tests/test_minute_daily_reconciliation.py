"""真实数据测试：分钟成交额/成交量合计 vs 日线对账（需要离线数据；缺数据自动 skip）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.data.quality import reconcile_minute_vs_daily

pytestmark = pytest.mark.live

SAMPLE_DAYS = [("20240102", 2024), ("20240603", 2024), ("20230103", 2023)]


def _norm(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [c.lower() for c in out.columns]
    for cand in ("ts_code", "code", "symbol"):
        if "security_id" not in out.columns and cand in out.columns:
            out = out.rename(columns={cand: "security_id"})
    return out


@pytest.mark.parametrize("day,year", SAMPLE_DAYS)
def test_minute_sum_equals_daily(dataset, day, year):
    minute = _norm(dataset.load_minute_day(day, year))
    daily = _norm(dataset.load_daily_day(day))
    daily = daily.drop_duplicates(subset=["security_id"]).set_index("security_id")

    m = minute.groupby("security_id")[["amount", "volume"]].sum()
    common = m.index.intersection(daily.index)
    assert len(common) > 0

    failed = []
    n = 0
    for sid in common[:2000]:
        d = daily.loc[sid]
        r = reconcile_minute_vs_daily(
            minute[minute["security_id"] == sid],
            daily_amount=float(d["amount"]),
            daily_volume=float(d["volume"]),
            tol=1e-4,
        )
        if r.status == "FAIL":
            failed.append((sid, r.metrics, r.notes))
        n += 1
    assert not failed, f"{len(failed)}/{n} 只对账失败，示例：{failed[:3]}"


def test_missing_daily_is_skip_not_pass():
    m = pd.DataFrame({"volume": [100.0], "amount": [1000.0]})
    r = reconcile_minute_vs_daily(m, daily_amount=0.0, daily_volume=0.0)
    assert r.status == "SKIP"
    r2 = reconcile_minute_vs_daily(m, daily_amount=None, daily_volume=None)
    assert r2.status == "SKIP"