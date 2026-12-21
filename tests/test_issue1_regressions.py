"""GitHub Issue #1 复审意见回归测试（P0-01/02/03、P1-04/05/06、P2-07）。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tail_close.data.corporate_actions import (
    BOTH_INVALID,
    ENTRY_INVALID,
    EXIT_INVALID,
    VALID,
    adjustment_ratio,
    adjustment_status,
    panel_adjustment_columns,
)
from tail_close.analysis.market_breadth import (
    _hac_joint_state_contrast,
    breadth_state_daily,
    breadth_state_summary,
)
from tail_close.backtest.engine import CostModel
from tail_close.backtest.ledger import PortfolioLedger
from tail_close.backtest.metrics import (
    daily_portfolio_returns,
    nav_daily_returns,
    performance_stats,
)
from tail_close.data.corporate_actions import ENTRY_INVALID
from tail_close.data.sessions import Board, expected_time_labels
from tail_close.data.universe import (
    build_tradable_pool,
    strict_pool_coverage_by_year_board,
)

pytestmark = pytest.mark.synthetic
ZERO = CostModel(0, 0, 0, 0, 0)
SID = "000001.SZ"
DAYS = ["20240102", "20240103", "20240104", "20240105"]


# ----------------------------------------------------------------- P0-01
def _full_day_minute(day: str, sid: str, volumes: dict[str, float] | None = None) -> pd.DataFrame:
    rows = []
    for lab in expected_time_labels(Board.SZ_MAIN):
        clock = lab.strftime("%H:%M")
        rows.append(dict(
            timestamp=pd.Timestamp(f"{day[:4]}-{day[4:6]}-{day[6:]} {clock}:00"),
            security_id=sid, open=10.0, high=10.0, low=10.0, close=10.0,
            volume=(volumes or {}).get(clock, 0.0), amount=0.0,
        ))
    return pd.DataFrame(rows)


def test_p0_01_cutoff_pool_ignores_post_cutoff_and_daily_final_volume():
    minute = _full_day_minute(DAYS[0], SID, {"14:31": 100.0})
    daily_high = pd.DataFrame({"security_id": [SID], "volume": [100.0], "close": [10.0]})
    daily_zero = pd.DataFrame({"security_id": [SID], "volume": [0.0], "close": [10.0]})
    p1 = build_tradable_pool(minute, daily_high, PathStub(), DAYS[0], exclude_st=False, cutoff="14:30").set_index("security_id")
    p2 = build_tradable_pool(minute, daily_zero, PathStub(), DAYS[0], exclude_st=False, cutoff="14:30").set_index("security_id")
    # 截止 14:30 累计成交量为 0 → 停牌不可买，不能被 14:31 成交量或当日最终日线量“解锁”
    assert bool(p1.loc[SID, "suspended"]) is True
    assert bool(p1.loc[SID, "tradable"]) is False
    assert p1.loc[SID, "volume_asof"] == 0
    pd.testing.assert_series_equal(p1.loc[SID, ["suspended", "tradable", "volume_asof"]],
                                   p2.loc[SID, ["suspended", "tradable", "volume_asof"]])
    # 扰动 cutoff 之后的分钟量：股票池和截止累计量不变
    minute2 = minute.copy()
    minute2.loc[minute2["timestamp"].dt.strftime("%H:%M") == "14:31", "volume"] = 999_999.0
    p3 = build_tradable_pool(minute2, daily_high, PathStub(), DAYS[0], exclude_st=False, cutoff="14:30").set_index("security_id")
    assert bool(p3.loc[SID, "tradable"]) == bool(p1.loc[SID, "tradable"])
    assert p3.loc[SID, "volume_asof"] == 0


def test_p0_01_prefix_morning_volume_and_incomplete_window_flag():
    full = _full_day_minute(DAYS[0], SID, {"09:31": 100.0})
    prefix = full[full["timestamp"].dt.strftime("%H:%M") <= "14:30"].copy()
    p = build_tradable_pool(prefix, pd.DataFrame({"security_id": [SID]}), PathStub(), DAYS[0], exclude_st=False, cutoff="14:30").set_index("security_id")
    assert bool(p.loc[SID, "tradable"]) is True
    assert bool(p.loc[SID, "volume_window_complete"]) is True
    tail = full[full["timestamp"].dt.strftime("%H:%M") >= "14:20"].copy()  # tail 窗口无成交
    p2 = build_tradable_pool(tail, pd.DataFrame({"security_id": [SID]}), PathStub(), DAYS[0], exclude_st=False, cutoff="14:30").set_index("security_id")
    assert bool(p2.loc[SID, "suspended"]) is True
    assert bool(p2.loc[SID, "volume_window_complete"]) is False
    assert p2.loc[SID, "suspended_basis"] == "zero_volume_window_incomplete"


class PathStub:
    """不存在 ST 表的目录桩：exclude_st=False 时不会读取。"""
    def __truediv__(self, other):
        return self

    def __fspath__(self):
        return "."


# ----------------------------------------------------------------- P0-02
def test_p0_02_entry_adj_missing_is_isolated_not_filled_at_one():
    led = PortfolioLedger(ZERO, initial_cash=10_000)
    opened = led.open_positions(
        DAYS[0], [SID], pd.Series({SID: 10.0}), None, 1000,
        entry_adj=pd.Series({SID: np.nan}),
    )
    assert opened == 0 and not led.positions
    assert led.cash == 10_000
    assert led.trades[-1].status == "SKIP_ADJ_INVALID"
    assert len(led.adj_anomalies) == 1 and led.adj_anomalies[0]["phase"] == "entry"


def test_p0_02_exit_adj_missing_defers_and_records_anomaly():
    led = PortfolioLedger(ZERO, initial_cash=10_000)
    led.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 1000,
                       entry_adj=pd.Series({SID: 2.0}))
    closed = led.try_close(DAYS[1], pd.Series({SID: 10.0}), None,
                           exit_adj=pd.Series({SID: np.nan}))
    assert closed == 0 and SID in led.positions
    assert led.cash == 9_000  # 未结算，不会因单边缺失制造虚假现金变化
    assert led.trades[-1].status == "DEFERRED_ADJ_INVALID"
    assert led.adj_anomalies[-1]["status"] == EXIT_INVALID
    # 次日因子恢复，按双边有效结算：因子 2→2 无变化，卖出 1000 元
    closed2 = led.try_close(DAYS[2], pd.Series({SID: 10.0}), None,
                            exit_adj=pd.Series({SID: 2.0}))
    assert closed2 == 1 and led.cash == pytest.approx(10_000.0)


def test_p0_02_both_missing_and_nonpositive_panel_are_nan_and_ledger_isolated():
    assert adjustment_status(np.nan, np.nan) == BOTH_INVALID
    assert adjustment_status(1.0, np.nan) == EXIT_INVALID
    assert adjustment_status(np.nan, 1.0) == ENTRY_INVALID
    assert np.isnan(adjustment_ratio(1.0, 0.0))
    assert adjustment_ratio(1.0, 2.0) == 2.0

    idx = pd.Index(["A", "B", "C", "D", "E"])
    a_in = pd.Series({"A": 1.0, "B": 1.0, "C": np.nan, "D": np.nan, "E": 1.0}).reindex(idx)
    a_out = pd.Series({"A": 2.0, "B": np.nan, "C": 2.0, "D": np.nan, "E": -1.0}).reindex(idx)
    ratio, valid, status = panel_adjustment_columns(a_in, a_out, idx)
    assert valid.tolist() == [True, False, False, False, False]
    assert ratio.loc["A"] == 2.0
    assert ratio[~valid].isna().all()
    assert status.loc["B"] == EXIT_INVALID and status.loc["C"] == ENTRY_INVALID
    assert status.loc["D"] == BOTH_INVALID and status.loc["E"] == EXIT_INVALID

    # 账本：非正/缺失入场因子隔离，非正退出因子顺延
    led = PortfolioLedger(ZERO, initial_cash=10_000)
    assert led.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 1000,
                              entry_adj=pd.Series({SID: 0.0})) == 0
    assert led.trades[-1].status == "SKIP_ADJ_INVALID"
    led.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 1000,
                       entry_adj=pd.Series({SID: 1.0}))
    assert led.try_close(DAYS[1], pd.Series({SID: 10.0}), None,
                         exit_adj=pd.Series({SID: -2.0})) == 0
    assert led.adj_anomalies[-1]["status"] == EXIT_INVALID


def test_p0_02_panel_adj_valid_and_missing_propagate_to_fwd_ret(tmp_path):
    from tail_close.analysis.panel import build_eval_panel

    specs = {"000001.SZ": (10.0, 0.0)}
    minutes = {d: _panel_minute(d, specs) for d in ("20240101", "20240102", "20240103")}
    dailies = {
        "20240101": _panel_daily(10.0, adj=1.0),
        "20240102": _panel_daily(10.0, adj=1.0),
        "20240103": _panel_daily(11.0, adj=np.nan),  # 退出日复权因子缺失
    }
    ds = _PanelDS(["20240101", "20240102", "20240103"], minutes, dailies)
    panel = build_eval_panel(ds, "20240101", "20240103", st_dir=tmp_path, exclude_st=False)
    row = panel.set_index("security_id").loc["000001.SZ"]
    assert row["adj_status"] == EXIT_INVALID
    assert bool(row["adj_valid"]) is False
    assert pd.isna(row["fwd_ret"])  # 不能静默补 1 后给出虚假收益
    # 双边有效时正常计算
    dailies["20240103"] = _panel_daily(11.0, adj=2.0)
    panel2 = build_eval_panel(_PanelDS(["20240101", "20240102", "20240103"], minutes, dailies),
                              "20240101", "20240103", st_dir=tmp_path, exclude_st=False)
    row2 = panel2.set_index("security_id").loc["000001.SZ"]
    assert row2["adj_status"] == VALID
    assert bool(row2["adj_valid"]) is True
    assert row2["fwd_ret"] == pytest.approx(11.0 * 2.0 / 10.0 - 1.0)


def _panel_minute(day: str, specs: dict[str, tuple[float, float]]) -> pd.DataFrame:
    rows = []
    for sid, (base, drift) in specs.items():
        px = base
        for i, lab in enumerate(expected_time_labels(Board.SZ_MAIN)):
            px = px * (1 + drift) if i > 0 else base
            rows.append(dict(
                trade_date=day, timestamp=pd.Timestamp(f"{day[:4]}-{day[4:6]}-{day[6:]} {lab.strftime('%H:%M')}:00"),
                security_id=sid, open=px, high=px, low=px, close=px,
                volume=1_000_000.0, amount=1_000_000.0 * px, pre_close=base,
            ))
    return pd.DataFrame(rows)


def _panel_daily(open_: float, adj) -> pd.DataFrame:
    return pd.DataFrame([dict(
        security_id="000001.SZ", open=open_, high=open_, low=open_, close=open_,
        pre_close=10.0, volume=241_000_000.0, amount=241e7, adj_factor=adj,
    )])


class _PanelDS:
    def __init__(self, days, minutes, dailies):
        self._days, self._minutes, self._dailies = days, minutes, dailies

    def daily_days(self):
        return self._days

    def load_minute_day(self, day, year=None):
        return self._minutes[day].copy()

    def load_daily_day(self, day):
        return self._dailies[day].copy()


# ----------------------------------------------------------------- P0-03
def test_p0_03_split_mark_to_market_matches_cash_settlement_no_drawdown():
    led = PortfolioLedger(ZERO, initial_cash=10_000)
    led.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 1000,
                       entry_adj=pd.Series({SID: 1.0}))
    led.record_nav(DAYS[0], pd.Series({SID: 10.0}))
    assert led.equity(pd.Series({SID: 10.0})) == pytest.approx(10_000.0)
    # 拆股：价格 10→5，因子 1→2；次日退出受阻（跌停/停牌）
    led.try_close(DAYS[1], pd.Series({SID: 5.0}), pd.Series({SID: True}),
                  exit_adj=pd.Series({SID: 2.0}))
    assert led.positions[SID].shares == pytest.approx(200.0)
    led.record_nav(DAYS[1], pd.Series({SID: 5.0}))
    nav1 = led.nav_frame()
    assert nav1.iloc[-1]["equity"] == pytest.approx(10_000.0)
    assert nav1.iloc[-1]["daily_return"] == pytest.approx(0.0)
    # 下一日同价卖出：现金权益与盯市完全一致
    led.try_close(DAYS[2], pd.Series({SID: 5.0}), None,
                  exit_adj=pd.Series({SID: 2.0}))
    led.record_nav(DAYS[2], pd.Series({SID: 5.0}))
    assert led.cash == pytest.approx(10_000.0)
    nav = led.nav_frame()
    assert nav["equity"].iloc[-1] == pytest.approx(10_000.0)
    stats = performance_stats(nav_daily_returns(nav))
    assert stats["max_drawdown"] == pytest.approx(0.0, abs=1e-12)
    assert nav["equity"].tolist() == pytest.approx([10_000.0, 10_000.0, 10_000.0])
    tr = led.to_frame().iloc[-1]
    assert tr["status"] == "FILLED" and tr["net_return"] == pytest.approx(0.0)


# ----------------------------------------------------------------- P1-04
def test_p1_04_participation_limit_skips_and_partial_fills():
    led = PortfolioLedger(ZERO, initial_cash=100_000, max_participation=0.1)
    # 100 股容量 * 10% = 10 股 < 1 手 → 不成交并记录
    led.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 1000,
                       entry_volume=pd.Series({SID: 100.0}))
    t0 = led.trades[-1]
    assert t0.status == "SKIP_LIQUIDITY" and t0.filled_shares == 0 and t0.requested_shares == 100
    assert not led.positions

    # 分钟成交 5000 股 * 10% = 500 股容量；预算 100000 想买 10000 股 → 部分成交 500 股
    led.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 100_000,
                       entry_volume=pd.Series({SID: 5000.0}))
    pos = led.positions[SID]
    assert pos.shares == 500 and pos.partial_fill is True and pos.available_volume == 500
    led.try_close(DAYS[1], pd.Series({SID: 10.0}), None)
    t1 = led.trades[-1]
    assert t1.status == "FILLED" and t1.partial_fill is True
    assert t1.requested_shares == 10_000 and t1.filled_shares == 500
    assert t1.filled_shares <= t1.available_volume

    # 无参与率限制的旧接口仍按成交量整数容量硬约束（100% 参与率）
    led2 = PortfolioLedger(ZERO, initial_cash=100_000, max_participation=1.0)
    led2.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 100_000,
                        entry_volume=pd.Series({SID: 100.0}))
    assert led2.positions[SID].shares == 100
    assert led2.positions[SID].shares <= 100.0 * 1.0


# ----------------------------------------------------------------- P1-05
def test_p1_05_cumulative_account_return_not_used_as_daily_return():
    bad = pd.DataFrame({
        "trade_date": [DAYS[0], DAYS[1]],
        "status": ["FILLED", "FILLED"],
        "net_return": [0.10, 0.10],
        "account_return": [0.10, 0.10],  # 累计收益连续两天 10% → 逐日应为 [10%, 0%]
    })
    with pytest.raises(ValueError):
        daily_portfolio_returns(bad)
    # 显式去掉累计列后只做逐笔归因（按开仓日）
    attr = daily_portfolio_returns(bad.drop(columns=["account_return"]))
    assert attr.tolist() == pytest.approx([0.10, 0.10])


def test_p1_05_nav_daily_returns_include_no_trade_and_delayed_exit_days():
    led = PortfolioLedger(ZERO, initial_cash=10_000)
    # 用 50% 仓位：day0 买入后无交易；day1 跌停顺延（无交易）；day2 卖出
    led.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 5000,
                       entry_adj=pd.Series({SID: 1.0}))
    led.record_nav(DAYS[0], pd.Series({SID: 10.0}))
    led.try_close(DAYS[1], pd.Series({SID: 9.0}), pd.Series({SID: True}),
                  exit_adj=pd.Series({SID: 1.0}))
    led.record_nav(DAYS[1], pd.Series({SID: 9.0}))
    led.try_close(DAYS[2], pd.Series({SID: 11.0}), None,
                  exit_adj=pd.Series({SID: 1.0}))
    led.record_nav(DAYS[2], pd.Series({SID: 11.0}))
    nav = led.nav_frame()
    r = nav_daily_returns(nav)
    assert len(r) == 3  # 包含无交易日与延迟退出日
    assert r.loc[DAYS[0]] == pytest.approx(0.0)
    assert r.loc[DAYS[1]] == pytest.approx(9500 / 10000 - 1)  # 5000 现金 + 500 股 * 9
    assert r.loc[DAYS[2]] == pytest.approx(10500 / 9500 - 1)  # 5000 现金 + 500 股 * 11
    tr = led.to_frame()
    assert daily_portfolio_returns(tr.drop(columns=["account_return"])).index.tolist() == [DAYS[0]]


# ----------------------------------------------------------------- P1-06
def test_p1_06_strict_pool_coverage_by_year_and_board():
    rows = []
    # 2024 主板沪：6 原始 = 1 已知ST + 1 未知ST + 1 其他排除 + 3 可选
    specs = [
        ("20240102", "主板沪", False, True, True),    # 已知 ST 剔除
        ("20240102", "主板沪", False, False, False),  # ST 未知剔除
        ("20240102", "主板沪", False, True, False),   # 其他排除（停牌/日线缺失）
        ("20240102", "主板沪", True, True, False),
        ("20240103", "主板沪", True, True, False),
        ("20240103", "主板沪", True, True, False),
        # 2024 创业板：2 原始 = 2 未知 ST 剔除
        ("20240102", "创业板", False, False, False),
        ("20240103", "创业板", False, False, False),
        # 2025 创业板：1 可选
        ("20250102", "创业板", True, True, True),
    ]
    for d, b, trad, known, st in specs:
        rows.append(dict(trade_date=d, security_id="X", board=b, tradable=trad, st_known=known, is_st=st))
    out = strict_pool_coverage_by_year_board(pd.DataFrame(rows)).set_index(["year", "board"])
    r = out.loc[("2024", "主板沪")]
    assert (r["raw"], r["known_st_rows"], r["st_excluded"], r["unknown_st_rows"],
            r["other_excluded"], r["final_tradable"]) == (6, 5, 1, 1, 1, 3)
    assert r["raw"] == r["st_excluded"] + r["unknown_st_rows"] + r["other_excluded"] + r["final_tradable"]
    assert r["denominator"] == "raw_rows" and r["tradable_share"] == pytest.approx(3 / 6)
    cy = out.loc[("2024", "创业板")]
    assert (cy["raw"], cy["unknown_st_rows"], cy["final_tradable"]) == (2, 2, 0)
    assert out.loc[("2025", "创业板"), "final_tradable"] == 1


# ----------------------------------------------------------------- P2-07
def _breadth_panel(n: int = 35, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2024-01-02", periods=n).strftime("%Y%m%d")
    rows = []
    for i, d in enumerate(dates):
        val = 0.02 * np.sin(i / 2.5) + 0.0003 * i + rng.normal(0, 0.001)
        fwd = 0.01 * np.sin(i / 3.0) + rng.normal(0, 0.002)
        for sid in ("A", "B"):
            rows.append(dict(
                trade_date=d, security_id=sid,
                preclose_to_cutoff_ret=val + (0.001 if sid == "B" else -0.001),
                close_vs_vwap_full=val, ret_20_fixed=val,
                fwd_ret=fwd, tradable=True,
            ))
    return pd.DataFrame(rows)


def test_p2_07_causal_thresholds_do_not_change_when_future_dates_appended():
    base = _breadth_panel(35)
    full = breadth_state_daily(base, indicators=["mkt_ret_mean"], mode="causal", min_history=10)
    # 追加未来 10 天且指标/收益极端，历史日期状态必须完全不变
    extra_days = pd.bdate_range("2024-02-20", periods=10).strftime("%Y%m%d")
    extra = []
    for i, d in enumerate(extra_days):
        for sid in ("A", "B"):
            extra.append(dict(
                trade_date=d, security_id=sid,
                preclose_to_cutoff_ret=(10.0 + i) if sid == "A" else -10.0,
                close_vs_vwap_full=10.0, ret_20_fixed=10.0,
                fwd_ret=0.99, tradable=True,
            ))
    padded = pd.concat([base, pd.DataFrame(extra)], ignore_index=True)
    full2 = breadth_state_daily(padded, indicators=["mkt_ret_mean"], mode="causal", min_history=10)
    key = ["trade_date"]
    m1 = full.set_index(key)["state"].sort_index()
    m2 = full2.set_index(key)["state"].loc[m1.index].sort_index()
    pd.testing.assert_series_equal(m1, m2)
    assert (full["state"] == "历史不足").any()  # 历史不足显式标记
    assert "历史不足" not in set(full["state"]) or set(full2["state"]) >= {"历史不足"}


def test_p2_07_summary_uses_full_calendar_joint_benchmark_and_hac():
    panel = _breadth_panel(35)
    daily, summary = breadth_state_summary(panel, indicators=["mkt_ret_mean"], mode="causal", min_history=10)
    assert len(summary) >= 2
    # mean_benchmark 必须是完整交易日序列的均值，而不是状态内子集的均值
    market_ret = daily.groupby("trade_date")["pool_fwd_ret"].first().dropna()
    assert (summary["mean_benchmark"] - market_ret.mean()).abs().max() < 1e-12
    assert (summary["n_days_total"] == len(market_ret)).all()
    # 与完整时间序列联合 OLS+HAC 对比一致
    gi = daily.sort_values("trade_date").reset_index(drop=True)
    for _, row in summary.iterrows():
        j = _hac_joint_state_contrast(gi["state"], gi["pool_fwd_ret"], row["state"])
        assert row["mean_excess"] == pytest.approx(j["diff"])
        assert row["nw_t_excess"] == pytest.approx(j["t"], nan_ok=True)
    # 仅 3 个状态内日期且间隔不均时，仍以完整序列估计（t 非 nan 且基准均值含全部日期）
    y = pd.Series([0.01, 0.0, 0.0, 0.02, -0.01, 0.0, 0.03, 0.0, -0.02, 0.0, 0.0, 0.04])
    states = pd.Series(["高", "中", "中", "高", "中", "中", "高", "中", "中", "中", "中", "低"])
    j = _hac_joint_state_contrast(states, y, "高")
    assert j["mean_benchmark"] == pytest.approx(y.mean())
    assert j["mean_state"] == pytest.approx(y[y.index[states == "高"]].mean())
    assert np.isfinite(j["t"])
