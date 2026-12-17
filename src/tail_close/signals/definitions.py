"""信号定义：S1=14:30 / S2=14:45 / S3=14:55（S4 盘后固定价格已被移出范围）。

每个信号由"截止时点 + 因子权重 + 选股数"构成，全部参数化，不在代码里写死魔法数字。

纪律：
- 信号必须只用 cutoff 及之前的 bar（见 tail_factors）；
- 选股只在当日可交易池内进行（已剔除北交所 / ST / 停牌 / 日线缺失）；
- S4 已被移除：本地数据无盘后固定价格交易记录，不可回测。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time
from typing import Mapping

import pandas as pd

from tail_close.factors.base import prepare_factor, zscore
from tail_close.factors.tail_factors import compute_tail_factors


@dataclass(frozen=True)
class SignalSpec:
    name: str
    cutoff: time
    weights: Mapping[str, float] = field(default_factory=dict)
    top_n: int = 50

    @property
    def cutoff_str(self) -> str:
        return self.cutoff.strftime("%H:%M")


# 默认权重（Phase 1 的起点，不是最终结论；需在 Phase 2 做因子检验后再定）
S1 = SignalSpec(
    name="S1",
    cutoff=time(14, 30),
    weights={"ret_5": 0.4, "vol_accel": 0.3, "close_vs_vwap": 0.3},
    top_n=50,
)
S2 = SignalSpec(
    name="S2",
    cutoff=time(14, 45),
    weights={"ret_5": 0.35, "vol_accel": 0.25, "close_vs_vwap": 0.2, "rel_volume": 0.2},
    top_n=50,
)
S3 = SignalSpec(
    name="S3",
    cutoff=time(14, 55),
    weights={"ret_5": 0.3, "vol_accel": 0.25, "amount_share": 0.2, "high_pos": 0.25},
    top_n=50,
)

ALL_SIGNALS: tuple[SignalSpec, ...] = (S1, S2, S3)

# 反转信号（Phase 5 真实数据结论：尾盘强势/高波动因子与次日开盘收益稳定负相关）
# 选因子原则：只保留三年 IC 符号一致、相关性较低的因子；波动率权重最高。
R1 = SignalSpec(
    name="R1",
    cutoff=time(14, 30),
    weights={"volatility": -0.5, "ret_5": -0.3, "day_ret": -0.2},
    top_n=50,
)
R2 = SignalSpec(
    name="R2",
    cutoff=time(14, 45),
    weights={"volatility": -0.5, "ret_5": -0.3, "day_ret": -0.2},
    top_n=50,
)
R3 = SignalSpec(
    name="R3",
    cutoff=time(14, 55),
    weights={"volatility": -0.5, "ret_5": -0.3, "day_ret": -0.2},
    top_n=50,
)
REVERSAL_SIGNALS: tuple[SignalSpec, ...] = (R1, R2, R3)
# 兼容统一注册表
ALL_REGISTERED_SIGNALS: tuple[SignalSpec, ...] = ALL_SIGNALS + REVERSAL_SIGNALS


def composite_score(
    factors: pd.DataFrame,
    spec: SignalSpec,
    context: pd.DataFrame | None = None,
) -> pd.Series:
    """按权重把各因子的横截面 z-score 加权求和。缺因子的样本记 NaN。

    context: 可选，index 与 factors 对齐的 DataFrame，需含 `board` 列，
    若有 `float_mv` 列则做「板块 × 市值 5 档」中性化后再 z-score（`factors.base.prepare_factor`）；
    为 None 时退化为原始 z-score（与早期版本行为一致）。
    """
    total = pd.Series(0.0, index=factors.index, dtype="float64")
    weight_sum = 0.0
    for name, w in spec.weights.items():
        if name not in factors.columns:
            raise KeyError(f"因子 {name} 不存在（可用: {list(factors.columns)}）")
        if context is not None:
            tmp = context.copy()
            tmp["_f"] = pd.to_numeric(factors[name], errors="coerce")
            z = prepare_factor(
                tmp, "_f", board_col="board",
                size_col="float_mv" if "float_mv" in tmp.columns else None,
            )
        else:
            # 默认路径同样先 1%/99% 缩尾再 z-score，避免 vol_accel 等长尾因子主导合成分
            from tail_close.factors.base import winsorize

            z = zscore(winsorize(factors[name]))
        total = total.add(z.fillna(0.0) * w, fill_value=0.0)
        weight_sum += abs(w)
    if weight_sum == 0:
        raise ValueError("权重全为 0")
    return total / weight_sum


def select_top(score: pd.Series, top_n: int, eligible: pd.Series | None = None) -> pd.Series:
    """在可选池内按得分取前 top_n。返回 0/1 标记（1=选中）。"""
    s = score.dropna()
    if eligible is not None:
        s = s[eligible.reindex(s.index).fillna(False).astype(bool)]
    if s.empty or top_n <= 0:
        return pd.Series(0, index=score.index, dtype=int)
    chosen = s.sort_values(ascending=False).head(top_n).index
    out = pd.Series(0, index=score.index, dtype=int)
    out.loc[chosen] = 1
    return out


def run_signal(
    tail_day: pd.DataFrame,
    spec: SignalSpec,
    eligible: pd.Series | None = None,
    prev_daily: pd.DataFrame | None = None,
    neutral_context: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """单日单信号：从尾盘切片到选股结果。

    返回：index=security_id 的表，含各因子、score、selected
    """
    factors = compute_tail_factors(tail_day, spec.cutoff_str, prev_daily=prev_daily)
    out = factors.copy()
    out["score"] = composite_score(factors, spec, context=neutral_context)
    out["selected"] = select_top(out["score"], spec.top_n, eligible=eligible)
    return out
