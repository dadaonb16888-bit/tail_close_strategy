"""信号定义测试（合成数据，仅验证打分与选股逻辑）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.data.tail_slice import extract_tail_slice
from tail_close.signals.definitions import (
    ALL_SIGNALS,
    S1,
    S2,
    S3,
    SignalSpec,
    composite_score,
    run_signal,
    select_top,
)

pytestmark = pytest.mark.synthetic


def test_signal_specs_time_order():
    assert [s.cutoff_str for s in ALL_SIGNALS] == ["14:30", "14:45", "14:55"]
    assert S1.top_n == 50 and S2.top_n == 50 and S3.top_n == 50


def test_composite_score_is_weighted_z():
    idx = ["a", "b", "c", "d"]
    factors = pd.DataFrame({"x": [1.0, 2.0, 3.0, 4.0], "y": [4.0, 3.0, 2.0, 1.0]}, index=idx)
    spec = SignalSpec("T", S1.cutoff, {"x": 0.5, "y": 0.5}, top_n=2)
    s = composite_score(factors, spec)
    # x 的 z 与 y 的 z 相反 → 合成分应为 0
    assert s.abs().max() == pytest.approx(0.0, abs=1e-12)

    spec2 = SignalSpec("T2", S1.cutoff, {"x": 1.0}, top_n=2)
    s2 = composite_score(factors, spec2)
    assert s2.idxmax() == "d" and s2.idxmin() == "a"


def test_composite_score_missing_factor_raises():
    factors = pd.DataFrame({"x": [1.0, 2.0]})
    with pytest.raises(KeyError):
        composite_score(factors, SignalSpec("T", S1.cutoff, {"not_a_factor": 1.0}))


def test_select_top_respects_eligible():
    score = pd.Series({"a": 3.0, "b": 2.0, "c": 1.0})
    eligible = pd.Series({"a": False, "b": True, "c": True})
    sel = select_top(score, top_n=1, eligible=eligible)
    assert sel.to_dict() == {"a": 0, "b": 1, "c": 0}


def test_run_signal_on_synthetic(synthetic_minute_day):
    tail = extract_tail_slice(synthetic_minute_day)
    out = run_signal(tail, S1)
    assert set(out.index) == {"000001.SZ", "600519.SH"}
    assert {"score", "selected"} <= set(out.columns)
    # 两只都上涨/持平，选 1 只时选中更强的 000001.SZ
    spec = SignalSpec("T", S1.cutoff, S1.weights, top_n=1)
    out2 = run_signal(tail, spec)
    assert out2["selected"].sum() == 1