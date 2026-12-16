"""尾盘因子：全部基于"截至 cutoff 时点可见"的数据计算。

纪律（防未来函数）：
- 只用标签 <= cutoff 的 bar；
- 前一日的日线（prev_daily）只用来做相对量能的分母；
- 任何函数都不读 cutoff 之后的 bar，测试 test_no_lookahead 会锁死这一点。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

FACTOR_COLUMNS = [
    "ret_5",
    "ret_10",
    "vol_accel",
    "amount_share",
    "volatility",
    "close_vs_vwap",
    "high_pos",
    "day_ret",
    "rel_volume",
]


def _visible(tail: pd.DataFrame, cutoff: str) -> pd.DataFrame:
    """只取标签 <= cutoff 的 bar。"""
    clocks = tail["timestamp"].dt.strftime("%H:%M")
    return tail[clocks <= cutoff]


def compute_tail_factors(
    tail: pd.DataFrame,
    cutoff: str,
    prev_daily: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """单日单 cutoff 的尾盘因子。

    tail: 当日尾盘切片（需含 timestamp/security_id/close/high/low/volume/amount/pre_close）
    cutoff: 截止标签，如 "14:30"
    prev_daily: 可选的 T-1 日线（index=security_id，需含 volume/amount），
                用于 rel_volume 的分母；缺失则该因子为 NaN。

    返回：index=security_id，列 = FACTOR_COLUMNS
    """
    if tail.empty:
        return pd.DataFrame(columns=FACTOR_COLUMNS)

    df = _visible(tail, cutoff).sort_values(["security_id", "timestamp"])
    if df.empty:
        return pd.DataFrame(columns=FACTOR_COLUMNS)

    g = df.groupby("security_id", sort=False)
    close_last = g["close"].last()
    close_5 = g["close"].apply(lambda s: s.iloc[-6] if len(s) > 5 else np.nan)
    close_10 = g["close"].apply(lambda s: s.iloc[-11] if len(s) > 10 else np.nan)

    out = pd.DataFrame(index=close_last.index)
    out["ret_5"] = close_last / close_5 - 1
    out["ret_10"] = close_last / close_10 - 1

    # 量能加速：最后 5 根均量 / 之前 5 根均量
    last5 = df.groupby("security_id", sort=False)["volume"].apply(lambda s: s.iloc[-5:].mean())
    prev5 = df.groupby("security_id", sort=False)["volume"].apply(
        lambda s: s.iloc[-10:-5].mean() if len(s) >= 10 else np.nan
    )
    out["vol_accel"] = last5 / prev5.replace(0, np.nan)

    # 成交额占比：最后 5 根 / 可见窗口全部
    amt_total = g["amount"].sum()
    amt_last5 = df.groupby("security_id", sort=False)["amount"].apply(lambda s: s.iloc[-5:].sum())
    out["amount_share"] = amt_last5 / amt_total.replace(0, np.nan)

    # 波动：可见窗口 1 分钟收益标准差
    df = df.assign(_r=df.groupby("security_id")["close"].pct_change())
    out["volatility"] = df.groupby("security_id", sort=False)["_r"].std()

    # 收盘价相对可见窗口 VWAP
    vwap = g["amount"].sum() / g["volume"].sum().replace(0, np.nan)
    out["close_vs_vwap"] = close_last / vwap - 1

    # 可见窗口内的日内位置：(close - low) / (high - low)
    hi = g["high"].max()
    lo = g["low"].min()
    out["high_pos"] = (close_last - lo) / (hi - lo).replace(0, np.nan)

    # 当日至今涨跌（相对前收）
    pre_close = g["pre_close"].last() if "pre_close" in df.columns else np.nan
    out["day_ret"] = close_last / pre_close - 1

    # 相对量能：可见窗口成交量 / (T-1 成交量 / 241 * 可见 bar 数)
    if prev_daily is not None and not prev_daily.empty and "volume" in prev_daily.columns:
        n_bars = df.groupby("security_id", sort=False).size()
        prev_vol = prev_daily["volume"].reindex(out.index).astype(float)
        expected = prev_vol / 241.0 * n_bars
        out["rel_volume"] = df.groupby("security_id", sort=False)["volume"].sum() / expected.replace(0, np.nan)
    else:
        out["rel_volume"] = np.nan

    return out[FACTOR_COLUMNS]