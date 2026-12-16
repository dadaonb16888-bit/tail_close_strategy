"""Phase 4：平稳性/多重检验/安慰剂工具测试（合成数据）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.analysis.placebo import actual_daily_returns, placebo_draws, placebo_test
from tail_close.analysis.stats import benjamini_hochberg, empirical_p, p_from_t

pytestmark = pytest.mark.synthetic


def test_p_from_t_normal_approx():
    assert p_from_t(1.96) == pytest.approx(0.05, abs=5e-4)
    assert p_from_t(0.0) == pytest.approx(1.0)
    assert np.isnan(p_from_t(float("nan")))


def test_benjamini_hochberg_monotone_and_reject():
    p = pd.Series({"a": 0.01, "b": 0.02, "c": 0.03, "d": 0.50})
    r = benjamini_hochberg(p, alpha=0.05)
    assert list(r.index) == ["a", "b", "c", "d"]
    assert r["q"].is_monotonic_increasing
    assert r.loc["a", "reject"] and r.loc["c", "reject"]
    assert not r.loc["d", "reject"]
    assert r.loc["c", "q"] == pytest.approx(0.04)


def test_empirical_p():
    null = np.array([0.0, 0.1, 0.2, 0.3])
    assert empirical_p(0.5, null) == pytest.approx(1 / 5)
    assert empirical_p(-1.0, null) == pytest.approx(5 / 5)


@pytest.fixture()
def panel():
    rows = []
    for d in ("20240102", "20240103", "20240104"):
        for i in range(20):
            rows.append({
                "trade_date": d, "security_id": f"S{i:02d}", "tradable": True,
                "fwd_ret": 0.05 if i < 5 else 0.0,
            })
    return pd.DataFrame(rows)


def test_actual_daily_returns(panel):
    sel = {d: ["S00", "S01", "S02", "S03", "S04"] for d in ("20240102", "20240103", "20240104")}
    r = actual_daily_returns(panel, sel)
    assert len(r) == 3
    assert np.allclose(r.to_numpy(), 0.05)


def test_placebo_test_detects_informative_signal(panel):
    sel = {d: ["S00", "S01", "S02", "S03", "S04"] for d in ("20240102", "20240103", "20240104")}
    res = placebo_test(panel, sel, n_draws=200, seed=0)
    assert res["actual_mean"] == pytest.approx(0.05)
    assert res["null_mean"] < 0.05
    assert res["p_value"] < 0.05
    assert res["n_days"] == 3


def test_placebo_draws_shape(panel):
    draws = placebo_draws(panel, 5, n_draws=50, seed=1)
    assert draws.shape == (50,)
    assert draws.max() <= 0.05 + 1e-12