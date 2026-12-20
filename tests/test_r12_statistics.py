"""R12 统计检验升级测试：RankIC/Pearson 分列、HAC、方向性经验 p、并列分层。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tail_close.analysis.panel import evaluate_panel
from tail_close.analysis.validation import daily_ic, ic_summary, quantile_returns

pytestmark = pytest.mark.synthetic


def test_rank_and_pearson_ic_differ_on_nonlinear_monotone():
    x = pd.Series(np.exp(np.linspace(0, 4, 60)))
    y = x.rank()
    fac = pd.DataFrame({"f": x})
    rank_ic = daily_ic(fac, y, method="spearman")
    pearson_ic = daily_ic(fac, y, method="pearson")
    assert rank_ic["f"] == pytest.approx(1.0, abs=1e-9)
    assert pearson_ic["f"] < 0.95


def test_ic_summary_adds_hac_and_block_interval():
    rng = np.random.default_rng(0)
    ic = pd.DataFrame({"f": np.concatenate([rng.normal(0.02, 0.05, 120)])})
    s = ic_summary(ic, n_boot=200, block=5, seed=1)
    assert np.isfinite(s.loc["f", "ic_t_hac"])
    assert s.loc["f", "ci_lo"] < s.loc["f", "ic_mean"] < s.loc["f", "ci_hi"]
    assert s.loc["f", "hac_lag"] >= 0


def test_quantile_handling_of_ties_is_order_invariant():
    fac = pd.DataFrame({"f": [1.0, 1.0, 1.0, 2.0, 2.0, 3.0, 4.0, 5.0]})
    ret = pd.Series(np.arange(8, dtype=float))
    q1 = quantile_returns(fac, ret, n_quantiles=4)
    perm = [7, 0, 5, 2, 6, 1, 4, 3]
    q2 = quantile_returns(fac.iloc[perm], ret.iloc[perm], n_quantiles=4)
    pd.testing.assert_frame_equal(q1, q2)


def test_evaluate_panel_outputs_both_ic_families():
    rng = np.random.default_rng(2)
    rows = []
    for d in ("20240102", "20240103"):
        f = rng.normal(size=40)
        for i in range(40):
            rows.append({"trade_date": d, "security_id": f"S{i}", "tradable": True,
                         "f": f[i], "fwd_ret": 0.01 * f[i] + rng.normal(scale=0.001)})
    ev = evaluate_panel(pd.DataFrame(rows), factor_cols=["f"])
    assert set(ev) >= {"ic", "ic_summary", "ic_pearson", "ic_summary_pearson", "factor_corr_daily_mean"}
    assert ev["ic_summary"].loc["f", "ic_mean"] > 0.5
    assert ev["ic_summary_pearson"].loc["f", "ic_mean"] > 0.5


def test_placebo_directional_p_worse():
    scripts = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from run_placebo_fdr import run_placebo
    from tail_close.signals.definitions import S1

    rows = []
    for d in ("20240102", "20240103", "20240104"):
        for i in range(30):
            bad = 1.0 if i < 5 else 0.0
            rows.append({
                "trade_date": d, "security_id": f"S{i:02d}", "tradable": True,
                "ret_5": bad + i * 0.001, "vol_accel": bad, "close_vs_vwap": bad,
                "fwd_ret": -0.02 if i < 5 else 0.0,
            })
    res = run_placebo(pd.DataFrame(rows), S1, top_n=5, n_draws=200, seed=0)
    assert res["delta_vs_null"] < 0
    assert res["p_worse"] < 0.05
    assert res["p_better"] > 0.95