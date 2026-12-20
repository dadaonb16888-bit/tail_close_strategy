"""E01/E06 收益分段测试：区间复合对账与多退出时点（合成数据）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.analysis.decomposition import run_decomposition, summarize_decomposition
from tail_close.data.sessions import Board, expected_time_labels
from tail_close.signals.definitions import S1

pytestmark = pytest.mark.synthetic

DAYS = ["20240102", "20240103", "20240104", "20240105"]


class _DecompData:
    def daily_days(self):
        return DAYS

    def load_minute_day(self, day, year=None):
        labels = expected_time_labels(Board.SZ_MAIN)
        rows = []
        k = DAYS.index(day)
        for sid, drift in (("000001.SZ", 0.0002), ("600519.SH", -0.0001)):
            base = 10.0 * (1.02 ** k) if sid == "000001.SZ" else 100.0 * (0.99 ** k)
            for j, t in enumerate(labels):
                px = base * (1 + drift * j)
                rows.append(dict(
                    timestamp=pd.Timestamp(f"{day} {t}"), security_id=sid,
                    open=px, high=px * 1.001, low=px * 0.999, close=px,
                    volume=100_000.0, amount=100_000.0 * px, pre_close=base,
                ))
        return pd.DataFrame(rows)

    def load_daily_day(self, day):
        k = DAYS.index(day)
        return pd.DataFrame({
            "security_id": ["000001.SZ", "600519.SH"],
            "open": [10.2 * (1.02 ** k), 99.0 * (0.99 ** k)],
            "close": [10.0 * (1.02 ** k), 100.0 * (0.99 ** k)],
            "volume": [24_100_000.0, 24_100_000.0],
            "amount": [241_000_000.0, 241_000_000.0],
            "pre_close": [10.0 * (1.02 ** k), 100.0 * (0.99 ** k)],
        })


def test_decomposition_compounds_and_has_exit_matrix(tmp_path):
    ds = _DecompData()
    raw = run_decomposition(ds, DAYS[0], DAYS[-1], S1, top_n=1, st_dir=tmp_path)
    assert len(raw) == 2
    assert raw["entry_ok"].all()
    err_cols = [c for c in raw.columns if c.startswith("compound_error_")]
    assert len(err_cols) >= 7
    assert raw[err_cols].abs().max().max() < 1e-12

    daily, summary = summarize_decomposition(raw)
    assert not daily.empty and not summary.empty
    intervals = set(summary["interval"])
    assert {"入场→收盘", "收盘→次日开盘", "入场→次日开盘(复合)", "入场→09:35(复合)"} <= intervals
    assert summary.attrs["max_compound_error"] < 1e-12
    # 分段之和的复合应与主标签同量级且对账通过
    r = raw.set_index(["trade_date", "security_id"])
    comp = (1 + r["r_entry_to_close"]) * (1 + r["r_close_to_next_open"]) - 1
    assert np.allclose(comp, r["total_to_next_open"])