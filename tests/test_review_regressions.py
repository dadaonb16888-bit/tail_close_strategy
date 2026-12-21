"""第二轮外部复审（commit 43747d4）回归测试：锁定执行、账户、股票池与抽样口径修复。"""
from __future__ import annotations

import sys
from datetime import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from tail_close.backtest import pipeline as p
from tail_close.backtest.engine import CostModel
from tail_close.backtest.ledger import PortfolioLedger
from tail_close.backtest.metrics import daily_portfolio_returns, performance_stats
from tail_close.data.listing import new_listing_mask
from tail_close.data.sessions import Board, expected_time_labels
from tail_close.data.universe import build_tradable_pool
from tail_close.signals.definitions import S1, composite_score, select_top

pytestmark = pytest.mark.synthetic

ZERO = CostModel(0, 0, 0, 0, 0)
SID = "000001.SZ"
DAYS = ["20240102", "20240103", "20240104", "20240105"]


class _Data:
    def __init__(self, n: int = 1):
        self.ids = [f"{i + 1:06}.SZ" for i in range(n)]
        self.end = np.arange(n) * 0.01 + 10
        self.zero = False

    def daily_days(self):
        return DAYS

    def load_minute_day(self, d, year):
        rows = []
        for i, s in enumerate(self.ids):
            for j, t in enumerate(expected_time_labels(Board.SZ_MAIN)):
                px = 10 + max(0, j - 200) * 0.001 * (i + 1)
                v = 0 if self.zero and t == time(14, 31) else 100_000
                rows.append(dict(timestamp=pd.Timestamp(d + " " + str(t)), security_id=s,
                                 open=px, low=px, high=px, close=px, volume=v, amount=v * px, pre_close=10))
        return pd.DataFrame(rows)

    def load_daily_day(self, d):
        return pd.DataFrame(dict(security_id=self.ids, open=10.0, close=self.end,
                                 volume=24_100_000, amount=241_000_000, pre_close=10.0))


def _run(ds, tmp_path, **kw):
    cfg = p.BacktestConfig(DAYS[0], DAYS[-1], S1, top_n=1, capital=1050,
                           cash_constrained=True, cost=ZERO, exclude_st=False, **kw)
    return p.run_backtest(ds, cfg, st_dir=tmp_path).trades


def test_zero_volume_entry_rejected(tmp_path):
    ds = _Data()
    ds.zero = True
    tr = _run(ds, tmp_path)
    assert int((tr.status == "FILLED").sum()) == 0
    assert (tr.status == "SKIP_NO_VOLUME").any()


def test_next_close_does_not_pre_use_close_proceeds(tmp_path):
    tr = _run(_Data(), tmp_path, exit_rule="next_close")
    assert int((tr.status == "FILLED").sum()) == 1


def test_universe_ignores_last_bar_volume():
    df = pd.DataFrame(dict(security_id=[SID] * 241, volume=[0] * 241))
    daily = pd.DataFrame(dict(security_id=[SID]))
    before = bool(build_tradable_pool(df, daily, Path("."), DAYS[1], exclude_st=False).tradable.iloc[0])
    df.loc[240, "volume"] = 100
    after = bool(build_tradable_pool(df, daily, Path("."), DAYS[1], exclude_st=False).tradable.iloc[0])
    assert after == before


def test_old_stock_not_masked_as_new_listing():
    listing = pd.DataFrame(dict(security_id=[SID], first_date=["20100104"]))
    assert not bool(new_listing_mask(listing, DAYS, DAYS[1], 60).iloc[0])


def test_all_missing_factors_select_nothing():
    f = pd.DataFrame({k: [np.nan] * 3 for k in S1.weights})
    assert int(select_top(composite_score(f, S1), 1).sum()) == 0


def test_placebo_selection_does_not_depend_on_future_label():
    scripts = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from run_placebo_fdr import _selected_map

    panel = pd.DataFrame({k: [3.0, 2.0, 1.0] for k in S1.weights}).assign(
        tradable=True, trade_date=DAYS[1], security_id=["A", "B", "C"], fwd_ret=0.01
    )
    before = _selected_map(panel, S1, 1)
    panel.loc[0, "fwd_ret"] = np.nan
    assert _selected_map(panel, S1, 1) == before == {DAYS[1]: ["A"]}


def test_account_return_deferrals_and_initial_drawdown():
    led = PortfolioLedger(ZERO, initial_cash=10_000)
    led.open_positions(DAYS[0], [SID], pd.Series({SID: 10.0}), None, 1000)
    led.record_nav(DAYS[0], pd.Series({SID: 10.0}))
    led.try_close(DAYS[1], pd.Series({SID: 9.0}), pd.Series({SID: True}))
    led.record_nav(DAYS[1], pd.Series({SID: 9.0}))
    led.try_close(DAYS[2], pd.Series({SID: 11.0}), None)
    led.record_nav(DAYS[2], pd.Series({SID: 11.0}))
    tr = led.to_frame()
    assert len(led.positions) == 0
    # 账户口径用完整 NAV 逐日收益；逐笔口径需显式去掉累计 account_return 列
    nav_r = led.nav_frame().set_index("trade_date")["daily_return"]
    assert nav_r.loc[DAYS[0]] == pytest.approx(0.0)
    assert nav_r.loc[DAYS[1]] == pytest.approx(-0.01)
    assert nav_r.loc[DAYS[2]] == pytest.approx(10100 / 9900 - 1)
    with pytest.raises(ValueError):
        daily_portfolio_returns(tr)
    attr = daily_portfolio_returns(tr.drop(columns=["account_return"]))
    assert attr.iloc[0] == pytest.approx(0.1)
    assert int((tr.status == "DEFERRED").sum()) == 1
    assert round(performance_stats(pd.Series([-0.2]))["max_drawdown"], 6) == -0.2


def test_corporate_action_total_return():
    """10 元买入、除息价 9.90、复权因子补偿 0.10，经济损益应为零。"""
    led = PortfolioLedger(ZERO, initial_cash=10_000)
    led.open_positions(
        DAYS[0], [SID], pd.Series({SID: 10.0}), None, 1000,
        entry_adj=pd.Series({SID: 1.0}),
    )
    led.try_close(
        DAYS[1], pd.Series({SID: 9.90}), None,
        exit_adj=pd.Series({SID: 10.0 / 9.9}),
    )
    tr = led.to_frame()
    assert tr.iloc[-1]["gross_return"] == pytest.approx(0.0, abs=1e-12)
    assert tr.iloc[-1]["net_return"] == pytest.approx(0.0, abs=1e-12)
    assert led.cash == pytest.approx(10_000.0, rel=1e-12)


def test_neutral_size_input_invariant_to_final_close(tmp_path):
    ds = _Data(10)
    table = pd.DataFrame([dict(trade_date=d, security_id=s, float_shares=1000) for d in DAYS for s in ds.ids])
    seen = []
    real = p.run_signal

    def capture(*args, **kw):
        seen.append(kw["neutral_context"].float_mv.tolist())
        return real(*args, **kw)

    with patch.object(p, "_mktcap_table_for", return_value=table), patch.object(p, "run_signal", side_effect=capture):
        _run(ds, tmp_path, size_neutral=True)
        ds.end = ds.end[::-1].copy()
        _run(ds, tmp_path, size_neutral=True)
    assert seen[0] == seen[2]
