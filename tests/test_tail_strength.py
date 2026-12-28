import pandas as pd
import pytest

from tail_close.backtest.tail_strength import CLOCK, compute, run, trends
from tail_close.backtest.engine import CostModel

SID = "600000.SH"
DAYS = pd.bdate_range("2024-01-02", periods=23).strftime("%Y%m%d").tolist()


def sample(day, warm):
    i = DAYS.index(day)
    price = 10.4 if i == 21 else 10.6 if i == 22 else 9 + .05*i
    frame = pd.DataFrame([dict(close=price, open=price, volume=1000000,
        float_shares=300000000, total_shares=600000000, adj_factor=1.,
        up_limit=price if i == 10 else 11., down_limit=8., is_st=False,
        suspended=False, pre_close=10.)], index=[SID])
    if warm:
        return frame, None
    bars = pd.DataFrame(dict(close=price, volume=100000, amount=100000*price),
                        index=pd.MultiIndex.from_product([[SID], CLOCK]))
    return frame, bars


def test_clock_and_trend_equalities():
    assert CLOCK.index("14:30") == 210
    assert not trends(pd.DataFrame({SID:[1000]*20}), pd.Series({SID:1000}))[0][SID]


def test_first_signal_is_causal():
    h = [sample(d, True)[0] for d in DAYS[1:21]]
    m, b = sample(DAYS[21], False)
    _, f = next(compute(h,m,b))
    assert f.loc[SID,"V1.2"]
    b.loc[(SID,"14:31"),"close"] = 5
    m["close"] = 5
    m["volume"] = 0
    pd.testing.assert_frame_equal(f,next(compute(h,m,b))[1])
    assert next(compute(h,m,b.drop((SID,"09:35"))))[1].loc[SID,"reason"] == "minutes"


@pytest.mark.parametrize("defer", [True,False])
def test_matrix(tmp_path, defer):
    def data(day,warm):
        m,b = sample(day,warm)
        if day == DAYS[-1] and defer:
            b["volume"] = 0
        return m,b
    dest = tmp_path/"results"
    run(DAYS,DAYS[21],DAYS[21],data,dest,CostModel(0,0,0,0,0))
    summary = pd.read_csv(dest/"summary.csv")
    assert len(summary) == 16 and summary.entries.eq(1).all()
    assert summary.open_end.eq(int(defer)).all()
    if defer:
        assert summary.status.eq("unverified").all()
    else:
        assert summary.total_return.to_numpy() == pytest.approx([.00192]*16)
    entry = pd.read_csv(dest/"V1.1_0945/entries.csv").iloc[0]
    assert entry.entry_time == "14:31" and entry.shares == 9600


def test_invalid_calendar(tmp_path):
    with pytest.raises(ValueError, match="21 prior"):
        run(DAYS[1:], DAYS[21], DAYS[21], sample, tmp_path/"bad")


def test_breadth_threshold():
    h = [sample(d,True)[0] for d in DAYS[1:21]]
    m,b = sample(DAYS[21],False)
    symbols = [SID] + [str(600000+i)+".SH" for i in range(1,20)]
    def expand(df):
        out = pd.concat([df]*20)
        out.index = symbols
        return out
    m = expand(m)
    bars = pd.concat([b.droplevel(0)]*20,keys=symbols)
    for up in (9,8):
        m["pre_close"] = [10]*up+[11]*(20-up)
        _, f = next(compute([expand(g) for g in h],m,bars))
        assert bool(f.loc[SID,"V1.3"]) == (up==9)
        assert f.loc[SID,"V1.1"]


def test_archive_adapter(tmp_path,monkeypatch):
    import runpy
    from pathlib import Path
    from zipfile import ZipFile
    pit = tmp_path/"pit"
    pit.mkdir()
    parts = []
    (pit/"calendar.txt").write_text("\n".join(DAYS))
    data = tmp_path/"A股分钟数据"
    (data/"1m_price_zip").mkdir(parents=True)
    with ZipFile(data/"1d_price.zip","w") as daily, ZipFile(data/"1m_price_zip/2024.zip","w") as minute:
        for day in DAYS:
            m,b = sample(day,day<DAYS[21])
            m["security_id"] = SID
            m["trade_date"] = day
            parts.append(m)
            daily.writestr(f"1d_price/{day}.parquet",m[["security_id","close","open","volume"]].to_parquet(index=False))
            if b is not None:
                b["timestamp"] = pd.to_datetime([day+" "+t for t in CLOCK])
                b["security_id"] = SID
                minute.writestr(f"{day}.parquet",b.to_parquet(index=False))
    pd.concat(parts).to_csv(tmp_path/"context.csv",index=False)
    script = Path(__file__).parents[1]/"scripts/run_tail_strength.py"
    out = tmp_path/"results"
    monkeypatch.setattr("sys.argv",[str(script),"--root",str(tmp_path),"--pit",str(tmp_path/"imported"),
                                     "--calendar",str(pit/"calendar.txt"),"--context-source",str(tmp_path/"context.csv"),
                                     "--start",DAYS[21],"--end",DAYS[21],"--out",str(out)])
    runpy.run_path(str(script),run_name="__main__")
    assert pd.read_csv(out/"summary.csv").status.eq("ok").all()

def test_star_minimum_and_increment():
    from tail_close.backtest.ledger import PortfolioLedger
    sid = "688001.SH"
    for volume, shares in [(1990,0),(2090,209)]:
        book = PortfolioLedger(CostModel(),initial_cash=100000)
        book.open_positions(DAYS[0],[sid],{sid:10},None,100000,{sid:volume},star_lots=True)
        assert (book.positions[sid].shares if book.positions else 0) == shares


def test_calendar_and_missing_cross_year(tmp_path):
    from zipfile import ZipFile
    from tail_close.providers.offline_jinyue import OfflineDataset
    from tail_close.data.tail_inputs import inspect_inputs
    dates = pd.bdate_range(end="2024-12-31",periods=22).strftime("%Y%m%d").tolist()+["20250102"]
    (tmp_path/"calendar.txt").write_text("\n".join(dates))
    ds = OfflineDataset(tmp_path)
    ds.minute_dir.mkdir(parents=True)
    with ZipFile(ds.daily_zip,"w") as daily:
        for d in dates:
            (tmp_path/f"{d}.parquet").touch()
            daily.writestr(f"1d_price/{d}.parquet",b"x")
    with ZipFile(ds.minute_dir/"2024.zip","w") as z:
        z.writestr("20241231.parquet",b"x")
    report = inspect_inputs(ds,tmp_path,"20241231","20241231")
    assert not report["ready"] and report["bad_minute"] == ["20250102"]
    with ZipFile(ds.minute_dir/"2025.zip","w") as z:
        z.writestr("20250102.parquet",b"x")
    assert inspect_inputs(ds,tmp_path,"20241231","20241231")["ready"]
    (tmp_path/"calendar.txt").write_text("\n".join(dates[:-3]+dates[-2:]))
    assert "calendar omits" in str(inspect_inputs(ds,tmp_path,"20241231","20241231")["errors"])


def test_pit_import_status_and_units(tmp_path):
    from tail_close.data.tail_inputs import normalize, prepare
    df,_ = sample(DAYS[0],True)
    df["security_id"] = "000001"
    df["trade_date"] = DAYS[0]
    df["is_st"] = None
    df.to_csv(tmp_path/"source.csv",index=False)
    (tmp_path/"calendar.txt").write_text(DAYS[0])
    prepare(tmp_path/"source.csv",tmp_path/"calendar.txt",tmp_path/"out")
    got = pd.read_parquet(tmp_path/"out"/f"{DAYS[0]}.parquet")
    assert got.security_id.tolist() == ["000001"] and got.is_st.isna().all()
    with pytest.raises(ValueError,match="duplicate"):
        normalize(pd.concat([df,df]))
    with pytest.raises(ValueError,match="shares"):
        normalize(df.assign(total_shares=1))
    with pytest.raises(ValueError,match="suspension"):
        normalize(df.assign(suspended=None))
    with pytest.raises(ValueError,match="total_shares"):
        normalize(df.drop(columns="total_shares"))
