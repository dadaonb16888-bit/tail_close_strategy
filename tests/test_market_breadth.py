import numpy as np
import pandas as pd

from tail_close.analysis.market_breadth import (
    attach_market_breadth,
    breadth_state_daily,
    breadth_state_summary,
    daily_market_table,
    market_breadth_snapshot,
)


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


def _six_day_panel():
    rows = []
    for i, day in enumerate(["20240102", "20240103", "20240104", "20240105", "20240108", "20240109"]):
        # 广度从低到高，池收益也设为递增，便于检查状态与收益对应关系
        for j, sid in enumerate(["A", "B"]):
            up = j < (i % 3 + 1)
            intraday = (0.01 * (i + 1)) * (1 if up else -1)
            rows.append((
                day, sid, intraday, intraday,
                0.01 * i, 0.01 * i, True,
            ))
        rows.append((day, "Z", -0.05, -0.05, -0.05, 0.99, False))
    return pd.DataFrame(rows, columns=[
        "trade_date", "security_id", "preclose_to_cutoff_ret", "close_vs_vwap_full",
        "ret_20_fixed", "fwd_ret", "tradable",
    ])


def test_daily_market_table_excludes_untradable_and_has_pool_ret():
    panel = _six_day_panel()
    m = daily_market_table(panel)
    assert len(m) == 6
    assert (m["n_tradable"] == 2).all()
    assert np.isclose(m.iloc[-1]["pool_fwd_ret"], 0.05)
    assert np.isclose(m.iloc[0]["mkt_breadth_up"], 0.5)
    assert np.isclose(m.iloc[-1]["mkt_breadth_up"], 1.0)


def test_breadth_state_daily_and_summary():
    panel = _six_day_panel()
    daily = breadth_state_daily(panel, indicators=["mkt_ret_mean", "mkt_mom20_mean"], n_states=3)
    assert set(daily["state"]) == {"低", "中", "高"}
    assert len(daily) == 12
    # 状态由 breadth 排序决定：高状态对应高池收益
    high = daily[(daily["state"] == "高") & (daily["indicator"] == "mkt_ret_mean")]
    low = daily[(daily["state"] == "低") & (daily["indicator"] == "mkt_ret_mean")]
    assert high["pool_fwd_ret"].mean() > low["pool_fwd_ret"].mean()
    d2, summary = breadth_state_summary(panel, indicators=["mkt_ret_mean"], n_states=3)
    assert len(summary) == 3
    assert set(summary.columns) >= {"indicator", "state", "n_days", "mean_excess", "nw_t_excess"}
    assert summary["n_days"].sum() == 6
