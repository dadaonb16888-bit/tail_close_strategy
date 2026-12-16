"""Phase 2 因子检验工具测试（合成数据，仅验证公式正确）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.analysis.panel import evaluate_panel
from tail_close.analysis.validation import (
    daily_ic,
    factor_correlation,
    ic_summary,
    quantile_returns,
    shift_direction,
)

pytestmark = pytest.mark.synthetic


@pytest.fixture()
def cross_section():
    rng = np.random.default_rng(0)
    n = 200
    f1 = pd.Series(rng.normal(size=n), name="good")
    f2 = pd.Series(rng.normal(size=n), name="bad")
    f3 = pd.Series(1.0, index=range(n), name="const")
    fwd = pd.Series(0.01 * f1 - 0.01 * f2 + rng.normal(scale=0.001, size=n), index=f1.index)
    return pd.DataFrame({"good": f1, "bad": f2, "const": f3}), fwd


def test_daily_ic_signs(cross_section):
    factors, fwd = cross_section
    ic = daily_ic(factors, fwd)
    # fwd = 0.01*f1 − 0.01*f2 + 噪声 → 与 f1 的相关 ≈ 0.7
    assert ic["good"] > 0.6
    assert ic["bad"] < -0.6
    assert pd.isna(ic["const"])


def test_ic_summary_formulas():
    ic = pd.DataFrame({"f": [0.1, 0.2, -0.1, 0.0]})
    s = ic_summary(ic)
    assert s.loc["f", "n_days"] == 4
    assert s.loc["f", "ic_mean"] == pytest.approx(0.05)
    assert s.loc["f", "ic_pos_ratio"] == pytest.approx(0.5)
    expected_t = 0.05 / ic["f"].std(ddof=1) * np.sqrt(4)
    assert s.loc["f", "ic_t"] == pytest.approx(expected_t)


def test_quantile_returns_monotone(cross_section):
    factors, fwd = cross_section
    q = quantile_returns(factors, fwd, n_quantiles=5)
    good = q["good"].reindex(range(1, 6))
    assert good.iloc[-1] > good.iloc[0]
    assert good.iloc[-1] == good.max()
    bad = q["bad"].reindex(range(1, 6))
    assert bad.iloc[-1] < bad.iloc[0]
    assert bad.iloc[-1] == bad.min()


def test_factor_correlation_and_direction(cross_section):
    factors, fwd = cross_section
    corr = factor_correlation(factors.drop(columns=["const"]))
    assert corr.loc["good", "good"] == pytest.approx(1.0)
    ic = pd.DataFrame({"good": [0.1, 0.2], "bad": [-0.1, -0.2]})
    d = shift_direction(ic_summary(ic))
    assert d.loc["good", "direction"] == 1 and d.loc["bad", "direction"] == -1


def test_evaluate_panel_end_to_end():
    rng = np.random.default_rng(1)
    rows = []
    for d in ("20240102", "20240103", "20240104"):
        n = 60
        f = rng.normal(size=n)
        for i in range(n):
            rows.append({"trade_date": d, "security_id": f"S{i:03d}", "tradable": True,
                         "ret_5": f[i], "vol_accel": rng.normal(), "fwd_ret": 0.005 * f[i] + rng.normal(scale=0.001)})
    panel = pd.DataFrame(rows)
    ev = evaluate_panel(panel, factor_cols=["ret_5", "vol_accel"], n_quantiles=5)
    assert len(ev["ic"]) == 3
    assert ev["ic_summary"].loc["ret_5", "ic_mean"] > 0.5
    assert set(ev["quantile"].index) == {1, 2, 3, 4, 5}
    assert ev["factor_corr"].shape == (2, 2)