"""股票池与 ST 判定测试（合成数据验证逻辑；真实数据测试缺数据自动 skip）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.data.sessions import Board, board_of, in_scope
from tail_close.data.universe import (
    build_tradable_pool,
    st_from_limit,
    summarize_pool,
    suspension_flags,
)

pytestmark = pytest.mark.synthetic


def test_board_of_and_scope_excludes_bse():
    assert board_of("600519.SH") is Board.SH_MAIN
    assert board_of("000001.SZ") is Board.SZ_MAIN
    assert board_of("300750.SZ") is Board.CHINEXT
    assert board_of("688981.SH") is Board.STAR
    assert board_of("920000.BJ") is Board.BSE
    assert board_of("430047.BJ") is Board.BSE
    assert in_scope("600519.SH") and in_scope("300750.SZ")
    assert not in_scope("920000.BJ")


def test_st_from_limit_main_board():
    # 10 元前收，涨停 10.5 → 5% → ST
    assert st_from_limit(10.0, 10.5, "主板沪") == (True, True)
    # 涨停 11.0 → 10% → 非 ST
    assert st_from_limit(10.0, 11.0, "主板深") == (False, True)
    # 创业板 20% 涨停 → 不可判定
    assert st_from_limit(10.0, 12.0, "创业板") == (False, False)
    # 异常输入 → 未知
    assert st_from_limit(0, 10.5, "主板沪") == (False, False)
    assert st_from_limit(10.0, 10.7, "主板沪") == (False, False)


def _fake_day(security_id: str, n: int, volume: float) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "trade_date": "20240102",
            "timestamp": pd.date_range("2024-01-02 09:30", periods=n, freq="1min"),
            "security_id": security_id,
            "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0,
            "volume": volume, "amount": volume * 10.0,
        }
    )


def test_suspension_detected_by_241_zero_bars():
    minute = pd.concat(
        [
            _fake_day("000001.SZ", 241, 1_000.0),
            _fake_day("000002.SZ", 241, 0.0),   # 241 根全 0 → 停牌填充
            _fake_day("920000.BJ", 271, 1_000.0),  # 北交所
        ],
        ignore_index=True,
    )
    flags = suspension_flags(minute).set_index("security_id")
    assert bool(flags.loc["000001.SZ", "suspended"]) is False
    assert bool(flags.loc["000002.SZ", "suspended"]) is True
    assert bool(flags.loc["920000.BJ", "suspended"]) is False  # 271 根不算停牌


def test_build_tradable_pool_excludes_st_suspended_bse(tmp_path):
    st_dir = tmp_path / "st_table"
    st_dir.mkdir()
    pd.DataFrame(
        {
            "trade_date": ["20240102", "20240102", "20240102"],
            "security_id": ["000001.SZ", "000003.SZ", "300001.SZ"],
            "board": ["主板深", "主板深", "创业板"],
            "is_st": [False, True, False],
            "st_known": [True, True, False],
        }
    ).to_parquet(st_dir / "year=2024.parquet", index=False)

    minute = pd.concat(
        [
            _fake_day("000001.SZ", 241, 1_000.0),
            _fake_day("000002.SZ", 241, 0.0),
            _fake_day("000003.SZ", 241, 1_000.0),
            _fake_day("300001.SZ", 241, 1_000.0),
            _fake_day("920000.BJ", 271, 1_000.0),
        ],
        ignore_index=True,
    )
    daily = pd.DataFrame({"security_id": ["000001.SZ", "000003.SZ", "300001.SZ"], "close": [10.0, 10.0, 10.0]})

    pool = build_tradable_pool(minute, daily, st_dir, "20240102").set_index("security_id")
    assert "920000.BJ" not in pool.index
    assert pool.loc["000001.SZ", "tradable"]
    assert not pool.loc["000002.SZ", "tradable"]          # 停牌
    assert not pool.loc["000003.SZ", "tradable"]          # ST 剔除
    assert pool.loc["300001.SZ", "tradable"]              # 创业板未知 ST 默认保留
    assert not bool(pool.loc["300001.SZ", "st_known"])

    s = summarize_pool(pool.reset_index())
    assert s["st_excluded"] == 1 and s["st_unknown"] >= 1

    pool_drop = build_tradable_pool(minute, daily, st_dir, "20240102", drop_unknown_st=True).set_index("security_id")
    assert not pool_drop.loc["300001.SZ", "tradable"]     # 严格模式剔除未知