"""市值/流通股本表与中性化上下文测试（合成数据）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.data.market_cap import (
    build_mktcap_table_from_cross_section,
    float_mv_series,
    load_mktcap_table,
)
from tail_close.signals.definitions import S1, SignalSpec, composite_score

pytestmark = pytest.mark.synthetic


def test_build_mktcap_and_float_mv(tmp_path):
    d = tmp_path / "cs"
    d.mkdir()
    pd.DataFrame({
        "代码": ["000001", "600519", "920000"],
        "流通股本（股）": [1e9, 1e8, 5e8],
        "总市值（元）": [1e10, 2e12, 5e9],
    }).to_csv(d / "2026-01-05_金玥数据.csv", index=False)

    out = tmp_path / "mktcap"
    stats = build_mktcap_table_from_cross_section(d, out)
    assert stats["files"] == 1
    assert stats["rows"] == 2  # 北交所 920000 被过滤

    t = load_mktcap_table(out, 2026)
    assert set(t["security_id"]) == {"000001.SZ", "600519.SH"}
    assert t.loc[t["security_id"] == "000001.SZ", "float_shares"].iloc[0] == pytest.approx(1e9)

    close = pd.Series({"000001.SZ": 10.0, "600519.SH": 1500.0})
    fv = float_mv_series(t, "20260105", close)
    assert fv["000001.SZ"] == pytest.approx(1e10)
    assert fv["600519.SH"] == pytest.approx(1.5e11)
    assert pd.isna(float_mv_series(None, "20260105", close)["000001.SZ"])


def test_composite_score_board_neutral_context():
    idx = ["A1", "A2", "B1", "B2"]
    factors = pd.DataFrame({"x": [1.0, 2.0, 10.0, 11.0]}, index=idx)
    spec = SignalSpec("T", S1.cutoff, {"x": 1.0}, top_n=2)
    ctx = pd.DataFrame({"board": ["主板沪", "主板沪", "创业板", "创业板"]}, index=idx)

    plain = composite_score(factors, spec)
    neutral = composite_score(factors, spec, context=ctx)
    # 无中性化：创业板整体远高于主板
    assert plain["B2"] > plain["A2"] + 0.5
    # 板块中性后：组内相对位置相同 → 得分相同
    assert neutral["A2"] == pytest.approx(neutral["B2"])
    assert neutral["A1"] == pytest.approx(neutral["B1"])


def test_composite_score_with_float_mv_context():
    import numpy as np

    rng = np.random.default_rng(0)
    n = 20
    idx = [f"S{i:02d}" for i in range(n)]
    factors = pd.DataFrame({"x": rng.normal(size=n)}, index=idx)
    ctx = pd.DataFrame({
        "board": ["主板沪"] * 10 + ["创业板"] * 10,
        "float_mv": np.concatenate([np.exp(rng.uniform(20, 24, 10)), np.exp(rng.uniform(20, 24, 10))]),
    }, index=idx)
    spec = SignalSpec("T", S1.cutoff, {"x": 1.0}, top_n=3)
    s = composite_score(factors, spec, context=ctx)
    assert s.notna().all()
    assert s.nunique() > 1