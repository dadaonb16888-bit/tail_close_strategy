"""Phase 2：因子检验面板 —— 对每个交易日构造「尾盘因子 × 次日收益」横截面。

前向收益定义与策略一致（毛收益，未扣成本）：
    fwd_ret = T+1 开盘价 / 信号时点下一根 bar 的收盘价 − 1
这样 IC 衡量的就是"14:30 看到因子 → 14:31 买入 → T+1 开盘卖出"这个决策上的信息量。
"""
from __future__ import annotations

import gc
import shutil
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from tail_close.backtest.pipeline import _daily_panel, _load_minute_day, _minute_standardize, _pool_minute_frame
from tail_close.data.corporate_actions import panel_adjustment_columns
from tail_close.data.tail_slice import extract_tail_slice
from tail_close.data.universe import build_tradable_pool
from tail_close.factors.asof_factors import ASOF_COLUMNS, compute_asof_factors
from tail_close.factors.tail_factors import FACTOR_COLUMNS, compute_tail_factors
from tail_close.analysis.validation import (
    daily_factor_correlation,
    daily_ic,
    factor_correlation,
    ic_summary,
    quantile_returns,
)

DEFAULT_ST_DIR = Path(__file__).resolve().parents[3] / "data" / "metadata" / "st_table"


def _next_label(cutoff: str) -> str:
    t = datetime.strptime(cutoff, "%H:%M") + timedelta(minutes=1)
    return t.strftime("%H:%M")


def build_eval_panel(
    dataset,
    start: str,
    end: str,
    cutoff: str = "14:30",
    st_dir: Path | None = None,
    exclude_st: bool = True,
    drop_unknown_st: bool = False,
    factor_family: str = "legacy",
    include_segments: bool = False,
    chunk_dir: Path | None = None,
) -> pd.DataFrame:
    """逐日构造因子面板（长表）。每行 = 一个交易日的一只可交易股票。

    factor_family:
      - legacy：原 9 个尾盘局部因子（默认，保持历史口径）；
      - asof：R10 全天累计/固定窗口因子；
      - both：两族并列输出。
    include_segments: 追加 `ret_entry_to_close` 与 `ret_close_to_next_open` 两段收益，
                      与 `fwd_ret` 使用同一复权因子口径，便于 E01 收益来源分解。
    chunk_dir: 可选，逐日面板先落盘为 parquet 再在末尾合并，显著降低全年 as-of 面板构建的内存峰值。
    """
    if factor_family not in {"legacy", "asof", "both"}:
        raise ValueError("factor_family 必须是 legacy/asof/both")
    days = [d for d in dataset.daily_days() if start <= d <= end]
    st_dir = st_dir or DEFAULT_ST_DIR
    entry_label = _next_label(cutoff)
    rows: list = []
    chunk_files: list[Path] = []
    if chunk_dir is not None:
        chunk_dir = Path(chunk_dir)
        if chunk_dir.exists():
            shutil.rmtree(chunk_dir)
        chunk_dir.mkdir(parents=True, exist_ok=True)
    vol_history: deque = deque(maxlen=20)
    load_prefix = getattr(dataset, "load_minute_prefix", None)

    for i in range(1, len(days) - 1):
        prev_day, day, next_day = days[i - 1], days[i], days[i + 1]
        minute_day = _minute_standardize(_load_minute_day(dataset, day, int(day[:4])))
        tail = extract_tail_slice(minute_day)
        if tail.empty:
            continue
        daily_day = _daily_panel(dataset.load_daily_day(day))
        daily_prev = _daily_panel(dataset.load_daily_day(prev_day))
        daily_next = _daily_panel(dataset.load_daily_day(next_day))
        if "volume" in daily_prev.columns:
            vol_history.append(pd.to_numeric(daily_prev["volume"], errors="coerce").astype(float))

        pool_minute = _pool_minute_frame(dataset, minute_day, day, int(day[:4]), cutoff)
        pool = build_tradable_pool(
            pool_minute, daily_day.reset_index(), st_dir, day,
            exclude_st=exclude_st, drop_unknown_st=drop_unknown_st,
            cutoff=cutoff,
        ).set_index("security_id")

        factor_frames = []
        if factor_family in {"legacy", "both"}:
            factor_frames.append(compute_tail_factors(tail, cutoff, prev_daily=daily_prev[["volume", "amount"]]))
        if factor_family in {"asof", "both"}:
            if callable(load_prefix):
                prefix = _minute_standardize(load_prefix(day, int(day[:4]), cutoff))
            else:
                prefix = minute_day
            # 只保留 as-of 因子计算所需列，避免把 board/source/convention 等字符串列长期留在内存
            need_cols = [c for c in ("timestamp", "security_id", "open", "high", "low", "close", "volume", "amount", "pre_close")
                         if c in prefix.columns]
            prefix = prefix[need_cols]
            if vol_history:
                avg20 = pd.concat(list(vol_history), axis=1).mean(axis=1)
                prev_asof = pd.DataFrame({"avg_volume_20": avg20})
            else:
                prev_asof = None
            factor_frames.append(compute_asof_factors(prefix, cutoff, prev_daily=prev_asof))
            prefix = None
        factors = factor_frames[0]
        if len(factor_frames) == 2:
            factors = factors.join(factor_frames[1], how="outer")
        if factors.empty:
            continue

        entry = tail[tail["timestamp"].dt.strftime("%H:%M") == entry_label].set_index("security_id")["close"]
        entry = entry.reindex(factors.index).astype(float)
        exit_ = daily_next["open"].reindex(factors.index) if "open" in daily_next.columns else pd.Series(dtype=float)
        # 含公司行为的总回报：用买入日与卖出日的复权因子之比调整。
        # 任一端缺失或非正 → fwd_ret/分段收益置 NaN 并记录 adj_valid/adj_status，禁止静默补 1。
        adj_in = daily_day["adj_factor"] if "adj_factor" in daily_day.columns else None
        adj_out = daily_next["adj_factor"] if "adj_factor" in daily_next.columns else None
        ratio, adj_valid, adj_status = panel_adjustment_columns(adj_in, adj_out, factors.index)
        fwd = exit_.astype(float) * ratio / entry - 1.0

        p = factors.copy()
        p["fwd_ret"] = fwd.reindex(p.index)
        if include_segments:
            close_t = tail[tail["timestamp"].dt.strftime("%H:%M") == "15:00"].set_index("security_id")["close"]
            close_t = close_t.reindex(p.index).astype(float)
            p["ret_entry_to_close"] = close_t / entry - 1.0
            p["ret_close_to_next_open"] = exit_.astype(float) * ratio / close_t - 1.0
        p["tradable"] = pool["tradable"].reindex(p.index).fillna(False).astype(bool)
        p["is_st"] = pool["is_st"].reindex(p.index).fillna(False).astype(bool)
        p["st_known"] = pool["st_known"].reindex(p.index).fillna(False).astype(bool)
        p["suspended"] = pool["suspended"].reindex(p.index).fillna(False).astype(bool)
        p["in_daily"] = pool["in_daily"].reindex(p.index).fillna(False).astype(bool)
        p["volume_window_complete"] = pool["volume_window_complete"].reindex(p.index).fillna(False).astype(bool)
        p["board"] = p.index.map(lambda s: pool["board"].get(s, ""))
        p["adj_valid"] = adj_valid.reindex(p.index).fillna(False).astype(bool)
        p["adj_status"] = adj_status.reindex(p.index).fillna("").astype(str)
        p = p.reset_index()
        p["trade_date"] = day
        if chunk_dir is not None:
            chunk_files.append(chunk_dir / f"{len(chunk_files):05d}.parquet")
            p.to_parquet(chunk_files[-1], index=False)
            del p, minute_day, tail, daily_day, daily_prev, factors
            if i % 10 == 0:
                gc.collect()
        else:
            rows.append(p)

    if chunk_dir is not None:
        if not chunk_files:
            return pd.DataFrame()
        out = pd.concat((pd.read_parquet(f) for f in chunk_files), ignore_index=True)
        shutil.rmtree(chunk_dir, ignore_errors=True)
    else:
        if not rows:
            return pd.DataFrame()
        out = pd.concat(rows, ignore_index=True)
    factor_cols = list(FACTOR_COLUMNS) if factor_family == "legacy" else None
    if factor_family == "asof":
        factor_cols = list(ASOF_COLUMNS)
    elif factor_family == "both":
        factor_cols = list(dict.fromkeys(list(FACTOR_COLUMNS) + list(ASOF_COLUMNS)))
    base_cols = [
        "trade_date", "security_id", "board", "tradable", "is_st", "st_known",
        "suspended", "in_daily", "volume_window_complete", "adj_valid", "adj_status",
    ]
    label_cols = ["fwd_ret"]
    if include_segments:
        label_cols += ["ret_entry_to_close", "ret_close_to_next_open"]
    keep = [c for c in base_cols + factor_cols + label_cols if c in out.columns]
    out = out[keep]
    # 低基数文本列转 category，显著降低 2024 全年面板（约 100 万行）常驻内存
    for c in ("security_id", "board", "vwap_pattern"):
        if c in out.columns:
            out[c] = out[c].astype("category")
    return out


def evaluate_panel(
    panel: pd.DataFrame,
    factor_cols: list[str] | None = None,
    ret_col: str = "fwd_ret",
    n_quantiles: int = 5,
) -> dict:
    """面板 → RankIC/Pearson IC 序列、汇总、分层收益、逐日相关均值与 pooled 相关矩阵。"""
    if factor_cols is None:
        factor_cols = [c for c in FACTOR_COLUMNS if c in panel.columns]
        factor_cols += [c for c in ASOF_COLUMNS if c in panel.columns and c not in factor_cols]
        if not factor_cols:
            meta = {
                "trade_date", "security_id", "board", "tradable", "is_st", "st_known",
                "suspended", "in_daily", "volume_window_complete", "adj_valid", "adj_status",
                ret_col, "fwd_ret", "ret_entry_to_close", "ret_close_to_next_open", "vwap_pattern",
            }
            factor_cols = [
                c for c in panel.columns
                if c not in meta and pd.api.types.is_numeric_dtype(panel[c])
            ]
    # 只允许数值因子进入 IC/分层计算；字符串分类列（如 vwap_pattern）不得混入
    factor_cols = [c for c in factor_cols if c in panel.columns and pd.api.types.is_numeric_dtype(panel[c])]
    use = panel[panel["tradable"]].dropna(subset=[ret_col]) if "tradable" in panel.columns else panel.dropna(subset=[ret_col])
    if use.empty:
        return {
            "ic": pd.DataFrame(), "ic_summary": pd.DataFrame(),
            "ic_pearson": pd.DataFrame(), "ic_summary_pearson": pd.DataFrame(),
            "quantile": pd.DataFrame(), "factor_corr": pd.DataFrame(),
            "factor_corr_daily_mean": pd.DataFrame(),
        }
    use = use.copy()
    ic_rows, icp_rows, q_rows, corr_rows = {}, {}, {}, {}
    for d, g in use.groupby("trade_date", sort=True):
        ic_rows[d] = daily_ic(g[factor_cols], g[ret_col], method="spearman")
        icp_rows[d] = daily_ic(g[factor_cols], g[ret_col], method="pearson")
        q_rows[d] = quantile_returns(g[factor_cols], g[ret_col], n_quantiles=n_quantiles)
        corr_rows[d] = daily_factor_correlation(g[factor_cols], g[ret_col], method="spearman")
    ic = pd.DataFrame.from_dict(ic_rows, orient="index").sort_index()
    icp = pd.DataFrame.from_dict(icp_rows, orient="index").sort_index()
    qs = pd.concat(q_rows, names=["trade_date", "quantile"]).groupby(level="quantile").mean()
    daily_corr = pd.concat(corr_rows, names=["trade_date", "row"]).groupby(level="row").mean()
    return {
        "ic": ic,
        "ic_summary": ic_summary(ic),
        "ic_pearson": icp,
        "ic_summary_pearson": ic_summary(icp),
        "quantile": qs,
        "factor_corr": factor_correlation(use[factor_cols]),
        "factor_corr_daily_mean": daily_corr,
    }
