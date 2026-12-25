"""Phase 1 流水线端到端测试（合成数据，只验证各环节能串起来，不代表策略有效）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.backtest.pipeline import BacktestConfig, limit_rate, run_backtest
from tail_close.data.sessions import Board
from tail_close.signals.definitions import S1

pytestmark = pytest.mark.synthetic


def _minute_day(day: str, specs: dict[str, tuple[float, float]]) -> pd.DataFrame:
    """specs: security_id -> (base_price, per_bar_drift)"""
    from tail_close.data.sessions import expected_time_labels

    labels = [t.strftime("%H:%M") for t in expected_time_labels(Board.SH_MAIN)]
    rows = []
    for sid, (base, drift) in specs.items():
        px = base
        for i, lab in enumerate(labels):
            px = px * (1 + drift) if i > 0 else base
            vol = 1_000_000 if i < 211 else 3_000_000
            rows.append(
                dict(
                    trade_date=day,
                    timestamp=pd.Timestamp(f"2024-01-02 {lab}:00"),
                    security_id=sid,
                    board="主板深" if sid.startswith("00") else ("创业板" if sid.startswith("30") else "主板沪"),
                    open=px, high=px * 1.001, low=px * 0.999, close=px,
                    volume=vol, amount=vol * px, pre_close=base, pct_chg=0.0,
                )
            )
    return pd.DataFrame(rows)


class _FakeDataset:
    def __init__(self, days: list[str], minutes: dict[str, pd.DataFrame], dailies: dict[str, pd.DataFrame]):
        self._days = days
        self._minutes = minutes
        self._dailies = dailies

    def daily_days(self):
        return self._days

    def load_minute_day(self, day, year=None):
        return self._minutes[day].copy()

    def load_daily_day(self, day):
        return self._dailies[day].copy()


@pytest.fixture()
def fake_dataset():
    specs = {
        "000001.SZ": (10.0, 0.0002),   # 尾盘走强
        "600519.SH": (100.0, 0.0),     # 横盘
        "300001.SZ": (20.0, -0.0001),  # 尾盘走弱
    }
    minute = _minute_day("20240102", specs)
    daily_rows_mid = []
    for sid, (base, drift) in specs.items():
        close = base * (1 + drift) ** 240
        daily_rows_mid.append(dict(security_id=sid, open=base, high=close * 1.01, low=base * 0.99,
                                   close=close, pre_close=base, volume=241_000_000.0, amount=241e7))
    dailies = {
        "20240101": pd.DataFrame(daily_rows_mid).assign(close=lambda d: d["pre_close"]),
        "20240102": pd.DataFrame(daily_rows_mid),
        "20240103": pd.DataFrame(daily_rows_mid).assign(open=lambda d: d["close"] * 1.01, pre_close=lambda d: d["close"]),
    }
    return _FakeDataset(["20240101", "20240102", "20240103"], {"20240102": minute, "20240103": _minute_day("20240103", specs)}, dailies)


def test_pipeline_end_to_end_synthetic(fake_dataset, tmp_path):
    cfg = BacktestConfig(
        start="20240101", end="20240103", signal=S1, top_n=1, exit_rule="next_open",
        capital=1_000_000.0,
    )
    res = run_backtest(fake_dataset, cfg, st_dir=tmp_path)

    assert len(res.daily) == 1
    assert res.daily.iloc[0]["trade_date"] == "20240102"
    assert res.daily.iloc[0]["n_filled"] == 1

    t = res.trades.iloc[0]
    assert t["status"] == "FILLED"
    assert t["security_id"] == "000001.SZ"   # 走强的那只被选中
    assert t["exit_date"] == "20240103"
    assert t["entry_price"] == pytest.approx(10.0 * (1.0002) ** 211, rel=1e-6)  # 14:31 收盘价
    expected_exit = 10.0 * (1.0002) ** 240 * 1.01
    assert t["exit_price"] == pytest.approx(expected_exit, rel=1e-6)  # T+1 开盘
    assert t["net_return"] > t["gross_return"] - 0.02  # 成本吃掉一部分收益


def test_limit_rate_history():
    assert limit_rate(Board.CHINEXT, "20200102") == 0.10
    assert limit_rate(Board.CHINEXT, "20240102") == 0.20
    assert limit_rate(Board.STAR, "20240102") == 0.20
    assert limit_rate(Board.SH_MAIN, "20240102") == 0.10


def test_pipeline_skips_when_entry_at_limit_up(fake_dataset, tmp_path):
    # 000001.SZ 从 14:20 起拉到涨停价 11.0（前收 10.0 的主板 10%）→ 涨停买不到
    minute = fake_dataset._minutes["20240102"]
    mask = (minute["security_id"] == "000001.SZ") & (minute["timestamp"].dt.strftime("%H:%M") >= "14:20")
    minute.loc[mask, ["open", "high", "low", "close"]] = 11.0
    res = run_backtest(fake_dataset, BacktestConfig(start="20240101", end="20240103", signal=S1, top_n=1), st_dir=tmp_path)
    statuses = set(res.trades["status"])
    assert "SKIP_LIMIT_UP" in statuses