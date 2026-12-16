"""测试公共装置。

- 真实数据 fixture：数据缺失时自动 skip，绝不用合成数据冒充真实数据；
- 逻辑测试 fixture：构造数据只用于验证代码路径（标 synthetic），不代表任何回测结论。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

DATA_ROOT = Path(os.getenv("TAIL_CLOSE_DATA_ROOT", r"D:\BaiduNetdiskDownload\股票"))


def _dataset():
    from tail_close.providers.offline_jinyue import OfflineDataset

    return OfflineDataset(root=DATA_ROOT)


@pytest.fixture(scope="session")
def dataset():
    ds = _dataset()
    if not ds.available():
        pytest.skip(f"离线数据不可用：{DATA_ROOT}（不生成任何替代数据）")
    return ds


@pytest.fixture(scope="session")
def minute_2024(dataset):
    return dataset.load_minute_day("20240102", 2024)


@pytest.fixture(scope="session")
def daily_2024(dataset):
    return dataset.load_daily_day("20240102")


@pytest.fixture(scope="session")
def st_table_dir(dataset):
    d = Path(__file__).resolve().parents[1] / "data" / "metadata" / "st_table"
    if not (d / "year=2024.parquet").exists():
        pytest.skip("缺少 ST 表，请先运行 scripts/build_st_table.py")
    return d


# ------------------------------------------------------------ 合成数据（仅测逻辑）


@pytest.fixture(scope="session")
def synthetic_minute_day() -> pd.DataFrame:
    """构造一个两只有效股票 + 一只北交所的"单日 1 分钟"表，用以验证代码逻辑。

    - 000001.SZ：241 根，尾盘放量上涨
    - 600519.SH：241 根，尾盘平稳
    - 920000.BJ：271 根（北交所，必须被过滤）
    """
    from tail_close.data.sessions import expected_time_labels, Board

    rows = []
    labels = [t.strftime("%H:%M") for t in expected_time_labels(Board.SH_MAIN)]
    for sid, base, drift in (("000001.SZ", 10.0, 0.0002), ("600519.SH", 100.0, 0.0000)):
        px = base
        for i, lab in enumerate(labels):
            px = px * (1 + drift) if i > 0 else base
            vol = 1_000_000 if i < len(labels) - 30 else 5_000_000
            rows.append(
                dict(
                    trade_date="20240102",
                    timestamp=pd.Timestamp(f"2024-01-02 {lab}:00"),
                    security_id=sid,
                    board="主板沪" if sid.endswith(".SH") else "主板深",
                    open=px, high=px * 1.001, low=px * 0.999, close=px,
                    volume=vol, amount=vol * px, pre_close=base, pct_chg=0.0,
                )
            )
    bj = pd.DataFrame(rows[:271])
    bj["security_id"] = "920000.BJ"
    bj["board"] = "北交所"
    bj["timestamp"] = pd.date_range("2024-01-02 09:30", periods=271, freq="1min")
    return pd.concat([pd.DataFrame(rows), bj], ignore_index=True)