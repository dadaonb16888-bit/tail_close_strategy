"""E05 预登记简单组合：固定打分规则，不根据结果调权重。

候选组合（与 `docs/EXPERIMENT_REGISTRY.md` E05 一致）：
- random_pool：同池随机等权基准（按 trade_date+security_id 的 SHA256 固定排序，种子规则先于结果固定）；
- simple_momentum：固定 20 分钟收益 `ret_20_fixed`（越大越好）；
- low_volatility：60 分钟已实现波动率 `volatility_60`（越低越好）；
- vwap_pullback：只选 R10 预登记形态 `回踩企稳`，按 close_vs_vwap_full 降序；
- volume_price：`amount_accel_5_20` 与 `ret_20_fixed` 横截面 z 分数等权（放量且价格走强）；
- s1_legacy / r1_legacy：原 S1 / R1 信号（legacy 因子，沿用已登记权重）。

所有 z 分数只在当日可交易池内计算；无参数的固定规则不构成样本外调参证据。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

import pandas as pd

from tail_close.factors.base import winsorize, zscore
from tail_close.signals.definitions import R1, S1, composite_score


@dataclass(frozen=True)
class PortfolioDef:
    name: str
    family: str            # asof | legacy | random
    factors: tuple[tuple[str, float], ...] = ()
    pattern: str | None = None
    description: str = ""


PORTFOLIOS: tuple[PortfolioDef, ...] = (
    PortfolioDef("random_pool", "random", description="同池确定性随机等权 TopN"),
    PortfolioDef("simple_momentum", "asof", (("ret_20_fixed", 1.0),), description="20 分钟固定回看动量，越大越好"),
    PortfolioDef("low_volatility", "asof", (("volatility_60", -1.0),), description="60 分钟波动率，越低越好"),
    PortfolioDef("vwap_pullback", "asof", (("close_vs_vwap_full", 1.0),), pattern="回踩企稳", description="VWAP 回踩企稳形态内按 close_vs_vwap_full 排序"),
    PortfolioDef("volume_price", "asof", (("amount_accel_5_20", 0.5), ("ret_20_fixed", 0.5)), description="放量加速 + 价格走强等权 z 分数"),
    PortfolioDef("s1_legacy", "legacy", description="原 S1 信号（legacy 因子）"),
    PortfolioDef("r1_legacy", "legacy", description="原 R1 反转信号（legacy 因子）"),
)
PORTFOLIO_BY_NAME = {p.name: p for p in PORTFOLIOS}


def _z(series: pd.Series) -> pd.Series:
    x = winsorize(pd.to_numeric(series, errors="coerce"))
    return zscore(x)


def _random_score(index: pd.Index, trade_date: str) -> pd.Series:
    vals = []
    for sid in index:
        h = hashlib.sha256(f"{trade_date}:{sid}".encode("utf-8")).digest()
        vals.append(int.from_bytes(h[:8], "big") / float(2**64))
    return pd.Series(vals, index=index, dtype="float64")


def score_portfolio(
    name: str,
    asof_factors: pd.DataFrame | None,
    legacy_factors: pd.DataFrame | None,
    eligible: pd.Series,
    trade_date: str,
) -> pd.Series:
    """返回 index 与候选因子一致的得分；非可选池样本与缺数据样本为 NaN。"""
    if name not in PORTFOLIO_BY_NAME:
        raise KeyError(f"未登记的基线组合：{name}")
    spec = PORTFOLIO_BY_NAME[name]
    base = legacy_factors if spec.family == "legacy" else asof_factors
    if base is None or base.empty:
        return pd.Series(dtype="float64")
    elig = eligible.reindex(base.index).fillna(False).astype(bool)
    sub = base.loc[elig]
    out = pd.Series(float("nan"), index=base.index, dtype="float64")
    if sub.empty:
        return out
    if spec.family == "random":
        out.loc[sub.index] = _random_score(sub.index, trade_date)
        return out
    if spec.family == "legacy":
        signal = S1 if name == "s1_legacy" else R1
        out.loc[sub.index] = composite_score(sub, signal)
        return out
    if spec.pattern is not None:
        if "vwap_pattern" not in sub.columns:
            return out
        mask = sub["vwap_pattern"].astype(str) == spec.pattern
        col = spec.factors[0][0]
        if col not in sub.columns:
            return out
        vals = pd.to_numeric(sub[col], errors="coerce").where(mask)
        out.loc[sub.index] = vals
        return out
    total = pd.Series(0.0, index=sub.index, dtype="float64")
    any_valid = pd.Series(False, index=sub.index, dtype=bool)
    wsum = sum(abs(w) for _, w in spec.factors)
    for col, w in spec.factors:
        if col not in sub.columns:
            raise KeyError(f"组合 {name} 需要的因子 {col} 不存在")
        raw = pd.to_numeric(sub[col], errors="coerce")
        any_valid |= raw.notna()
        total = total.add(_z(raw).fillna(0.0) * w, fill_value=0.0)
    total = total / wsum
    total[~any_valid] = float("nan")
    out.loc[sub.index] = total
    return out
