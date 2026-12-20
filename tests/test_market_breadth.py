import numpy as np
import pandas as pd

from tail_close.analysis.market_breadth import attach_market_breadth, market_breadth_snapshot


def test_market_breadth_snapshot_basic():
    idx = pd.Index(["A", "B", "C", "D"], name="security_id")
    f = pd.DataFrame(
        {
            "preclose_to_cutoff_ret": [0.02, -0.01, 0.03, 0.0],
            "close_vs_vwap_full": [0.01, -0.02, 0.005, 0.0],
            "ret_20_fixed": [0.01, 0.0, -0.01, np.nan],
        },
        index=idx,
    )
    trad = pd.Series([True, True, True, False], index=idx)
    s = market_breadth_snapshot(f, trad)
    assert np.isclose(s["mkt_breadth_up"], 2 / 3)
    assert np.isclose(s["mkt_above_vwap_share"], 2 / 3)
    assert np.isclose(s["mkt_ret_mean"], (0.02 - 0.01 + 0.03) / 3)
    assert np.isclose(s["mkt_ret_median"], 0.02)
    assert s["mkt_dispersion"] > 0
    assert np.isclose(s["mkt_mom20_mean"], 0.0)


def test_attach_market_breadth_by_date():
    rows = [
        ("20240102", "A", 0.01, 0.01, 0.02, True),
        ("20240102", "B", -0.02, -0.01, 0.0, True),
        ("20240103", "A", 0.02, 0.02, 0.01, True),
        ("20240103", "B", 0.03, 0.01, 0.02, True),
    ]
    panel = pd.DataFrame(
        rows,
        columns=[
            "trade_date",
            "security_id",
            "preclose_to_cutoff_ret",
            "close_vs_vwap_full",
            "ret_20_fixed",
            "tradable",
        ],
    )
    out = attach_market_breadth(panel)
    d1 = out[out.trade_date == "20240102"]
    d2 = out[out.trade_date == "20240103"]
    assert np.allclose(d1["mkt_breadth_up"], 0.5)
    assert np.allclose(d2["mkt_breadth_up"], 1.0)
    assert np.allclose(d2["mkt_ret_mean"], 0.025)
    assert "mkt_dispersion" in out.columns