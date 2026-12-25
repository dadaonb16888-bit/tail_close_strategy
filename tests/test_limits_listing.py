"""涨跌停价表 / 上市退市日期表 / 新股过滤 测试（合成数据）。"""
from __future__ import annotations

import io
import zipfile

import pandas as pd
import pytest

from tail_close.backtest.pipeline import BacktestConfig, run_backtest
from tail_close.data.limits import build_limit_table, limit_series, load_limit_table
from tail_close.data.listing import build_listing_table, new_listing_mask, save_listing_table
from tail_close.data.sessions import Board, expected_time_labels
from tail_close.signals.definitions import S1

pytestmark = pytest.mark.synthetic


def test_build_and_load_limit_table(tmp_path):
    zpath = tmp_path / "full.zip"
    csv = "股票代码,交易日,前收盘价,当日涨停价\n000001.SZ,2024-01-02,10.0,11.0\n600519.SH,2024-01-02,100.0,110.0\n920000.BJ,2024-01-02,5.0,6.0\n"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("000001.SZ.csv", csv.encode("utf-8-sig"))
    out = tmp_path / "limit_price"
    stats = build_limit_table(zpath, out)
    assert stats["files"] == 1
    t = load_limit_table(out, 2024)
    assert len(t) == 2  # 北交所被过滤
    assert set(t["security_id"]) == {"000001.SZ", "600519.SH"}
    r = t.set_index("security_id")
    assert r.loc["000001.SZ", "up_limit"] == pytest.approx(11.0)
    assert r.loc["000001.SZ", "down_limit"] == pytest.approx(9.0)
    assert r.loc["600519.SH", "down_limit"] == pytest.approx(90.0)

    up, down = limit_series(t, "20240102", ["000001.SZ", "000002.SZ"])
    assert up.loc["000001.SZ"] == 11.0 and pd.isna(up.loc["000002.SZ"])
    assert down.loc["000001.SZ"] == 9.0
    up2, down2 = limit_series(None, "20240102", ["000001.SZ"])
    assert pd.isna(up2.loc["000001.SZ"])


def test_build_listing_table_and_new_listing_mask():
    day_iter = [
        ("20240101", ["A", "B"]),
        ("20240102", ["A", "B", "C"]),
        ("20240103", ["A", "C"]),
    ]
    t = build_listing_table(day_iter).set_index("security_id")
    assert t.loc["A", "first_date"] == "20240101" and t.loc["A", "n_days"] == 3
    assert t.loc["B", "last_date"] == "20240102"
    assert t.loc["C", "first_date"] == "20240102"

    cal = ["20240101", "20240102", "20240103"]
    mask = new_listing_mask(t.reset_index(), cal, "20240103", min_days=2)
    assert bool(mask["A"]) is False   # 已上市 2 个交易日差（idx 2-0=2），不小于 2
    assert bool(mask["C"]) is True    # 2-1=1 < 2 → 新股
    # 未知股票 → 保守按新股
    mask2 = new_listing_mask(pd.DataFrame({"security_id": ["A"], "first_date": ["20240101"]}), cal, "20240103", 2)
    assert "C" not in mask2.index


# ------------------------------------------------------------ pipeline 集成


def _minute_day(day: str, base: float = 10.0) -> pd.DataFrame:
    labels = [t.strftime("%H:%M") for t in expected_time_labels(Board.SH_MAIN)]
    rows = []
    px = base
    for i, lab in enumerate(labels):
        px = px * 1.0002 if i > 0 else base
        rows.append(dict(trade_date=day, timestamp=pd.Timestamp(f"2024-01-02 {lab}:00"), security_id="000001.SZ",
                         open=px, high=px * 1.001, low=px * 0.999, close=px,
                         volume=1_000_000.0, amount=1_000_000.0 * px, pre_close=base))
    return pd.DataFrame(rows)


def _daily_row(open_, close, pre):
    return pd.DataFrame([dict(security_id="000001.SZ", open=open_, high=max(open_, close), low=min(open_, close),
                              close=close, pre_close=pre, volume=241_000_000.0, amount=241e7)])


class _FakeDS:
    def __init__(self, days, minutes, dailies):
        self._days, self._minutes, self._dailies = days, minutes, dailies

    def daily_days(self):
        return self._days

    def load_minute_day(self, day, year=None):
        return self._minutes[day].copy()

    def load_daily_day(self, day):
        return self._dailies[day].copy()


@pytest.fixture()
def fake():
    days = ["20240101", "20240102", "20240103"]
    minutes = {d: _minute_day(d) for d in ("20240102", "20240103")}
    dailies = {
        "20240101": _daily_row(10.0, 10.0, 10.0),
        "20240102": _daily_row(10.0, 10.5, 10.0),
        "20240103": _daily_row(10.6, 10.7, 10.5),
    }
    return _FakeDS(days, minutes, dailies)


def test_pipeline_uses_real_limit_table_over_approximation(fake, tmp_path):
    # 入场价 ≈ 10.0×1.0002^211 ≈ 10.43。真实涨停价表给 10.42 → 应判涨停买不到；
    # 而「前收×1.1=11.0」的近似会误判为可买。
    ld = tmp_path / "limit_price"
    ld.mkdir()
    pd.DataFrame({
        "trade_date": ["20240102"], "security_id": ["000001.SZ"],
        "pre_close": [10.0], "up_limit": [10.42], "down_limit": [8.6],
    }).to_parquet(ld / "year=2024.parquet", index=False)

    st = tmp_path / "st_table"
    res = run_backtest(fake, BacktestConfig(start="20240101", end="20240103", signal=S1, top_n=1),
                       st_dir=st, limit_dir=ld)
    assert (res.trades["status"] == "SKIP_LIMIT_UP").any()

    res_fallback = run_backtest(fake, BacktestConfig(start="20240101", end="20240103", signal=S1, top_n=1, use_limit_table=False),
                                st_dir=st, limit_dir=ld)
    assert (res_fallback.trades["status"] == "FILLED").any()


def test_pipeline_min_listing_days_filters_new_stock(fake, tmp_path):
    st = tmp_path / "st_table"
    st.mkdir(parents=True, exist_ok=True)
    listing = pd.DataFrame({"security_id": ["000001.SZ"], "first_date": ["20240102"], "last_date": ["20240103"], "n_days": [2]})
    save_listing_table(listing, tmp_path)

    res = run_backtest(fake, BacktestConfig(start="20240101", end="20240103", signal=S1, top_n=1, min_listing_days=60),
                       st_dir=st, limit_dir=tmp_path / "limit_price")
    assert res.trades.empty or not (res.trades["status"] == "FILLED").any()

    res2 = run_backtest(fake, BacktestConfig(start="20240101", end="20240103", signal=S1, top_n=1),
                        st_dir=st, limit_dir=tmp_path / "limit_price")
    assert (res2.trades["status"] == "FILLED").any()


def test_pipeline_cash_constrained_and_size_neutral_flags(fake, tmp_path):
    st = tmp_path / "st_table"
    cfg = BacktestConfig(
        start="20240101", end="20240103", signal=S1, top_n=1,
        cash_constrained=True, size_neutral=True,
    )
    res = run_backtest(fake, cfg, st_dir=st, limit_dir=tmp_path / "limit_price", mktcap_dir=tmp_path / "mktcap")
    assert len(res.trades) >= 1
    assert (res.trades["status"] == "FILLED").any()
    assert not res.daily.empty