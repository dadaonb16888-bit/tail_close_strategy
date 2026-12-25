"""Third review: exit liquidity, stale marks, invalid corporate actions."""
import math
import pandas as pd
import pytest
from tail_close.backtest.engine import CostModel
from tail_close.backtest.ledger import PortfolioLedger
from tail_close.backtest.metrics import account_metrics
from tail_close.backtest.pipeline import _exit_volumes

S = "000001.SZ"
def series(v):
    return pd.Series({S:v})
def ledger(shares=100, adj=None):
    l=PortfolioLedger(CostModel(0,0,0,0,0), initial_cash=10000)
    l.open_positions("20240102",[S],series(10),None,shares*10,entry_adj=adj)
    l.record_nav("20240102",series(10))
    return l

@pytest.mark.parametrize("vol",[0,float("nan"),float("inf"),-1,99])
def test_exit_without_capacity(vol):
    l=ledger()
    cash=l.cash
    assert l.try_close("20240103",series(10),None,exit_volume=series(vol))==0
    assert l.cash==cash
    assert l.positions[S].shares==100
    assert l.trades[-1].status=="DEFERRED"

def test_partial_exit_and_final_aggregation():
    l=ledger(500)
    assert l.try_close("20240103",series(11),None,exit_volume=series(2000))==0
    assert l.cash==7200
    assert l.positions[S].shares==300
    assert l.trades[-1].status=="PARTIAL_EXIT"
    assert l.trades[-1].exit_filled_shares==200
    l.record_nav("20240103",series(11))
    assert l.nav_frame().equity.iloc[-1]==10500
    assert l.try_close("20240104",series(12),None,exit_volume=series(3000))==1
    assert l.cash==10800
    assert l.trades[-1].net_return==pytest.approx(.16)
    assert l.trades[-1].gross_return==pytest.approx(.16)

@pytest.mark.parametrize("mark",[9,11])
def test_missing_quote_carries_last_mark(mark):
    l=ledger()
    l.try_close("20240103",series(mark),series(True))
    l.record_nav("20240103",series(mark))
    l.try_close("20240104",series(float("nan")),None)
    l.record_nav("20240104",series(float("nan")))
    nav=l.nav_frame()
    assert nav.equity.iloc[-1]==9000+100*mark
    assert nav.valuation_status.iloc[-1]=="stale"
    assert "20240103" in nav.stale_positions.iloc[-1]

@pytest.mark.parametrize("bad",[float("nan"),0,-1])
def test_late_split_factor_blocks_unreliable_nav(bad):
    l=ledger(adj=series(1))
    l.try_close("20240103",series(5),None,exit_adj=series(bad))
    l.record_nav("20240103",series(5))
    assert l.cash==9000
    assert l.try_close("20240104",series(5),None,exit_adj=series(2))==1
    l.record_nav("20240104",series(5))
    nav=l.nav_frame()
    assert math.isnan(nav.equity.iloc[1])
    assert math.isnan(nav.daily_return.iloc[2])
    assert nav.equity.iloc[-1]==10000
    assert account_metrics(nav)["account_metrics_status"]=="unavailable"

def test_exit_capacity_only_uses_selected_clock():
    bars=pd.DataFrame({"timestamp":pd.to_datetime(["2024-01-03 09:30","2024-01-03 15:00"]),
                       "security_id":[S,S],"volume":[0,10000]})
    assert _exit_volumes(None,"20240103","open",bars).loc[S]==0
    assert _exit_volumes(None,"20240103","close",bars).loc[S]==10000
    bars.loc[1,"volume"]=999999
    assert _exit_volumes(None,"20240103","open",bars).loc[S]==0

@pytest.mark.parametrize("rule,label",[("next_open","09:30"),("next_close","15:00")])
def test_pipeline_exit_zero_volume_and_missing_final_day(tmp_path, rule, label):
    from tail_close.backtest.pipeline import BacktestConfig, run_backtest
    from tail_close.signals.definitions import S1
    from test_pipeline_synthetic import _FakeDataset, _minute_day
    days=["20240101","20240102","20240103"]
    spec={S:(10.,.0002)}
    entry=_minute_day(days[1],spec)
    exit_bars=_minute_day(days[2],spec)
    exit_bars.loc[exit_bars.timestamp.dt.strftime("%H:%M")==label,"volume"]=0
    daily=pd.DataFrame(dict(security_id=[S],open=[10.],close=[10.5],pre_close=[10.],volume=[10000000.],amount=[100000000.]))
    cfg=BacktestConfig(days[0],days[-1],S1,top_n=1,capital=10000,cash_constrained=True,exit_rule=rule,exclude_st=False)
    ds=_FakeDataset(days,{days[1]:entry,days[2]:exit_bars},{d:daily for d in days})
    res=run_backtest(ds,cfg,st_dir=tmp_path)
    assert "FILLED" not in res.trades.status.tolist()
    assert "OPEN_AT_END" in res.trades.status.tolist()
    assert res.nav.cash.iloc[-1]==res.nav.cash.iloc[0]
    del ds._minutes[days[2]]
    res=run_backtest(ds,cfg,st_dir=tmp_path)
    assert "FILLED" not in res.trades.status.tolist()
