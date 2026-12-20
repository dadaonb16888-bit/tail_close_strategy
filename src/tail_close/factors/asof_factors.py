"""R10 as-of 因子：截至 cutoff 时点可知的全天累计口径。

与 legacy `tail_factors.py` 的 9 因子并存，不覆盖旧字段：
- 旧 `ret_5/ret_10` 是「最近 5/10 根」局部窗口；这里 `ret_N_fixed` 用固定 N 分钟前（含午休）的价格。
- 旧 `close_vs_vwap` 是 14:20→cutoff 局部 VWAP；这里 `close_vs_vwap_full` 是 09:30→cutoff 全天累计 VWAP。
- 旧 `high_pos` 是局部区间；这里 `clv_full` 是全天截至 cutoff 的 CLV。
- 旧 `amount_share` 是最后 5 根占尾盘切片比例；这里 `apl10_asof/apl20_asof` 是最近 10/20 分钟成交额
  占 09:30→cutoff 累计成交额比例（不是收盘后 APL20）。
- 旧 `volatility` 窗口随 cutoff 变化；这里 `volatility_20/volatility_60` 固定窗口。
- 旧 `rel_volume` 用 T-1 全日量匀速外推；这里 `rel_volume_asof` 在有 T-1 20 日均量时优先使用均量。

纪律：函数自身再次按 cutoff 过滤，即使传入完整分钟数据也不会读取 cutoff 之后的 bar。
"""
from __future__ import annotations

from collections.abc import Iterable

import numpy as np
import pandas as pd

ASOF_FACTOR_COLUMNS = [
    "ret_5_fixed",
    "ret_10_fixed",
    "ret_20_fixed",
    "ret_60_fixed",
    "open_to_cutoff_ret",
    "preclose_to_cutoff_ret",
    "vwap_full",
    "close_vs_vwap_full",
    "clv_full",
    "vwap_slope_20",
    "above_vwap_share_60",
    "apl10_asof",
    "apl20_asof",
    "amount_accel_5_20",
    "rel_volume_asof",
    "volatility_20",
    "volatility_60",
]
ASOF_COLUMNS = ASOF_FACTOR_COLUMNS + ["vwap_pattern"]


def _cutoff_timestamp(df: pd.DataFrame, cutoff: str) -> pd.Timestamp:
    day = df["timestamp"].dt.normalize().iloc[0]
    h, m = (int(x) for x in cutoff.split(":"))
    return day + pd.Timedelta(hours=h, minutes=m)


def _last_at_or_before(close_ff: pd.DataFrame, ts_index: pd.DatetimeIndex, target: pd.Timestamp) -> pd.Series:
    pos = ts_index.searchsorted(target, side="right") - 1
    if pos < 0:
        return pd.Series(np.nan, index=close_ff.columns, dtype="float64")
    return close_ff.iloc[pos]


def classify_vwap_patterns(out: pd.DataFrame) -> pd.Series:
    """E02 的预登记四类 VWAP 形态（只用 cutoff 时点已知字段，规则固定不做调参）。

    - 跌破：close < 累计 VWAP；
    - 持续走强：close > VWAP、近 60 根 80% 以上在 VWAP 上方、20 分钟 VWAP 斜率为正；
    - 回踩企稳：close > VWAP、近 60 根至少一半在 VWAP 上方、最近 5 分钟收益为正；
    - 突破：close > VWAP、20 分钟 VWAP 斜率为正、20 分钟收益为正；
    - 其他：不满足以上条件。
    """
    close_above = out["close_vs_vwap_full"] > 0
    share = out["above_vwap_share_60"]
    slope = out["vwap_slope_20"]
    r5 = out["ret_5_fixed"]
    r20 = out["ret_20_fixed"]

    cond_break = out["close_vs_vwap_full"] < 0
    cond_strong = close_above & (share >= 0.8) & (slope > 0)
    cond_pullback = close_above & (share >= 0.5) & (r5 > 0)
    cond_breakout = close_above & (slope > 0) & (r20 > 0)

    pattern = pd.Series("其他", index=out.index, dtype="object")
    pattern.loc[cond_breakout] = "突破"
    pattern.loc[cond_pullback] = "回踩企稳"
    pattern.loc[cond_strong] = "持续走强"
    pattern.loc[cond_break] = "跌破"
    pattern = pattern.where(out["close_vs_vwap_full"].notna(), "缺失")
    return pattern


def compute_asof_factors(
    prefix: pd.DataFrame,
    cutoff: str,
    prev_daily: pd.DataFrame | None = None,
    lookbacks: Iterable[int] = (5, 10, 20, 60),
) -> pd.DataFrame:
    """计算截至 cutoff 的全天累计 as-of 因子。

    prefix: 当日 09:30 起的分钟数据（可含 cutoff 之后数据，本函数会先截止）；
            需有 timestamp/security_id/close/open/high/low/volume/amount/pre_close。
    prev_daily: 可选 T-1 日线，index=security_id；若含 `avg_volume_20` 优先用于量能分母，
                否则用 `volume` 作单日代理。
    返回 index=security_id，列 = ASOF_COLUMNS。
    """
    if prefix.empty:
        return pd.DataFrame(columns=ASOF_COLUMNS)
    if "timestamp" not in prefix.columns:
        raise KeyError("as-of 因子需要分钟 timestamp 列")
    df = prefix.copy()
    df.columns = [c.lower() for c in df.columns]
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    if "security_id" not in df.columns:
        for cand in ("code", "ts_code", "symbol"):
            if cand in df.columns:
                df = df.rename(columns={cand: "security_id"})
                break
    df["security_id"] = df["security_id"].astype(str)
    df = df[df["timestamp"].dt.strftime("%H:%M") <= cutoff]
    if df.empty:
        return pd.DataFrame(columns=ASOF_COLUMNS)
    df = df.sort_values(["security_id", "timestamp"])

    g = df.groupby("security_id", sort=False)
    close_last = g["close"].last().astype(float)
    out = pd.DataFrame(index=close_last.index)

    # 固定回看分钟：用完整时间索引上「<= 目标时刻的最后一根」价格，不按行号偷换窗口
    close_pivot = df.pivot(index="timestamp", columns="security_id", values="close").sort_index()
    close_pivot = close_pivot.astype(float).ffill()
    cutoff_ts = _cutoff_timestamp(df, cutoff)
    for n in lookbacks:
        target = cutoff_ts - pd.Timedelta(minutes=int(n))
        prev_px = _last_at_or_before(close_pivot, close_pivot.index, target).reindex(out.index)
        out[f"ret_{int(n)}_fixed"] = close_last / prev_px.replace(0, np.nan) - 1.0
    # 固定保留 5/10/20/60 列，允许调用方自定义 lookbacks
    for n in (5, 10, 20, 60):
        if f"ret_{n}_fixed" not in out.columns:
            target = cutoff_ts - pd.Timedelta(minutes=n)
            prev_px = _last_at_or_before(close_pivot, close_pivot.index, target).reindex(out.index)
            out[f"ret_{n}_fixed"] = close_last / prev_px.replace(0, np.nan) - 1.0

    open_first = g["open"].first().astype(float)
    out["open_to_cutoff_ret"] = close_last / open_first.replace(0, np.nan) - 1.0
    if "pre_close" in df.columns:
        pre_close = g["pre_close"].last().astype(float)
        out["preclose_to_cutoff_ret"] = close_last / pre_close.replace(0, np.nan) - 1.0
    else:
        out["preclose_to_cutoff_ret"] = np.nan

    amt_total = g["amount"].sum().astype(float)
    vol_total = g["volume"].sum().astype(float)
    vwap_full = amt_total / vol_total.replace(0, np.nan)
    out["vwap_full"] = vwap_full
    out["close_vs_vwap_full"] = close_last / vwap_full.replace(0, np.nan) - 1.0

    hi = g["high"].max().astype(float)
    lo = g["low"].min().astype(float)
    out["clv_full"] = (close_last - lo) / (hi - lo).replace(0, np.nan)

    # 每根 bar 的累计 VWAP，用于计算上方占比与 20 分钟 VWAP 斜率
    df["_cum_amt"] = df.groupby("security_id", sort=False)["amount"].cumsum()
    df["_cum_vol"] = df.groupby("security_id", sort=False)["volume"].cumsum()
    df["_vwap"] = df["_cum_amt"] / df["_cum_vol"].replace(0, np.nan)
    df["_above"] = (df["close"] > df["_vwap"]).astype(float)
    tail60 = df.groupby("security_id", sort=False).tail(60)
    out["above_vwap_share_60"] = tail60.groupby("security_id", sort=False)["_above"].mean()

    target20 = cutoff_ts - pd.Timedelta(minutes=20)
    at20 = df[df["timestamp"] <= target20].groupby("security_id", sort=False).tail(1).set_index("security_id")
    vwap_at20 = (at20["_cum_amt"] / at20["_cum_vol"].replace(0, np.nan)).reindex(out.index)
    out["vwap_slope_20"] = vwap_full / vwap_at20.replace(0, np.nan) - 1.0

    tail10 = df.groupby("security_id", sort=False).tail(10)
    tail20 = df.groupby("security_id", sort=False).tail(20)
    tail5 = df.groupby("security_id", sort=False).tail(5)
    amt10 = tail10.groupby("security_id", sort=False)["amount"].sum()
    amt20 = tail20.groupby("security_id", sort=False)["amount"].sum()
    amt5 = tail5.groupby("security_id", sort=False)["amount"].sum()
    out["apl10_asof"] = amt10.reindex(out.index) / amt_total.replace(0, np.nan)
    out["apl20_asof"] = amt20.reindex(out.index) / amt_total.replace(0, np.nan)
    out["amount_accel_5_20"] = (
        amt5.reindex(out.index) / 5.0
    ) / (amt20.reindex(out.index) / 20.0).replace(0, np.nan)

    if prev_daily is not None and not prev_daily.empty:
        base_col = "avg_volume_20" if "avg_volume_20" in prev_daily.columns else "volume"
        if base_col in prev_daily.columns:
            n_bars = g.size().reindex(out.index).astype(float)
            base_vol = prev_daily[base_col].reindex(out.index).astype(float)
            expected = base_vol / 241.0 * n_bars
            out["rel_volume_asof"] = vol_total.reindex(out.index) / expected.replace(0, np.nan)
        else:
            out["rel_volume_asof"] = np.nan
    else:
        out["rel_volume_asof"] = np.nan

    df["_r"] = df.groupby("security_id", sort=False)["close"].pct_change()
    for n in (20, 60):
        seg = df.groupby("security_id", sort=False).tail(n)
        out[f"volatility_{n}"] = seg.groupby("security_id", sort=False)["_r"].std()

    out = out.reindex(columns=ASOF_FACTOR_COLUMNS)
    out["vwap_pattern"] = classify_vwap_patterns(out)
    return out[ASOF_COLUMNS]