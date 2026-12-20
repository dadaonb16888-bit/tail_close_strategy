"""因子检验面板端到端测试（合成数据，仅验证面板构造与前向收益定义）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.analysis.panel import build_eval_panel
from tail_close.data.sessions import Board, expected_time_labels

pytestmark = pytest.mark.synthetic


def _minute_day(day: str, specs: dict[str, tuple[float, float]]) -> pd.DataFrame:
    labels = [t.strftime("%H:%M") for t in expected_time_labels(Board.SH_MAIN)]
    rows = []
    for sid, (base, drift) in specs.items():
        px = base
        for i, lab in enumerate(labels):
            px = px * (1 + drift) if i > 0 else base
            rows.append(
                dict(trade_date=day, timestamp=pd.Timestamp(f"2024-01-02 {lab}:00"), security_id=sid,
                     open=px, high=px * 1.001, low=px * 0.999, close=px,
                     volume=1_000_000.0, amount=1_000_000.0 * px, pre_close=base)
            )
    return pd.DataFrame(rows)


class _FakeDataset:
    def __init__(self, days, minutes, dailies):
        self._days, self._minutes, self._dailies = days, minutes, dailies

    def daily_days(self):
        return self._days

    def load_minute_day(self, day, year=None):
        return self._minutes[day].copy()

    def load_daily_day(self, day):
        return self._dailies[day].copy()


def _fake(tmp_path):
    specs = {"000001.SZ": (10.0, 0.0002), "600519.SH": (100.0, 0.0), "300001.SZ": (20.0, -0.0001)}
    minutes = {d: _minute_day(d, specs) for d in ("20240101", "20240102", "20240103")}
    base_rows = [dict(security_id=sid, open=b, high=b, low=b, close=b, pre_close=b, volume=241_000_000.0, amount=241e7)
                 for sid, (b, _) in specs.items()]
    dailies = {
        "20240101": pd.DataFrame(base_rows),
        "20240102": pd.DataFrame(base_rows),
        "20240103": pd.DataFrame(base_rows).assign(open=lambda d: d["close"] * 1.02, close=lambda d: d["close"] * 1.02),
    }
    return _FakeDataset(["20240101", "20240102", "20240103"], minutes, dailies)


def test_build_eval_panel_synthetic(tmp_path):
    ds = _fake(tmp_path)
    panel = build_eval_panel(ds, "20240101", "20240103", cutoff="14:30", st_dir=tmp_path)
    assert len(panel) == 3
    assert set(panel["trade_date"]) == {"20240102"}
    assert set(panel["security_id"]) == {"000001.SZ", "600519.SH", "300001.SZ"}
    assert panel["tradable"].all()

    # fwd_ret = T+1 开盘 / 14:31 收盘 − 1
    r = panel.set_index("security_id")
    exp = (10.0 * 1.02) / (10.0 * 1.0002**211) - 1
    assert r.loc["000001.SZ", "fwd_ret"] == pytest.approx(exp, rel=1e-6)
    assert r.loc["000001.SZ", "ret_5"] > 0
    assert r.loc["300001.SZ", "ret_5"] < 0
    assert {"ret_5", "vol_accel", "close_vs_vwap", "fwd_ret", "tradable"} <= set(panel.columns)


def test_build_eval_panel_asof_and_segments(tmp_path):
    ds = _fake(tmp_path)
    panel = build_eval_panel(
        ds, "20240101", "20240103", cutoff="14:30", st_dir=tmp_path,
        factor_family="asof", include_segments=True,
    )
    assert len(panel) == 3
    assert {"ret_5_fixed", "vwap_full", "apl20_asof", "vwap_pattern"} <= set(panel.columns)
    assert {"ret_entry_to_close", "ret_close_to_next_open"} <= set(panel.columns)
    r = panel.set_index("security_id")
    # 两段收益按同口径复合应回到 fwd_ret
    comp = (1 + r["ret_entry_to_close"]) * (1 + r["ret_close_to_next_open"]) - 1
    pd.testing.assert_series_equal(comp, r["fwd_ret"], check_names=False)


def test_build_eval_panel_chunked_matches_in_memory(tmp_path):
    ds = _fake(tmp_path)
    a = build_eval_panel(ds, "20240101", "20240103", cutoff="14:30", st_dir=tmp_path, factor_family="asof")
    b = build_eval_panel(ds, "20240101", "20240103", cutoff="14:30", st_dir=tmp_path, factor_family="asof",
                         chunk_dir=tmp_path / "chunks")
    assert len(a) == len(b) == 3
    assert set(b.columns) == set(a.columns)
    assert not (tmp_path / "chunks").exists()  # 合并后清理临时分块
    pd.testing.assert_frame_equal(a.sort_values("security_id").reset_index(drop=True),
                                  b.sort_values("security_id").reset_index(drop=True))
