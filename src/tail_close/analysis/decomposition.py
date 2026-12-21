"""E01/E06：把一笔尾盘隔夜交易拆成可对账的连续区间。

同一候选、同一复权口径下：
    entry（信号后下一根 bar 收盘） → T 日 15:00 收盘 → T+1 开盘 → T+1 指定退出时点
    (1 + 入场→收盘) * (1 + 收盘→次日开盘) * (1 + 次日开盘→退出) - 1 == 入场→退出总收益

T+1 退出时点包括：09:35、10:00、10:30、11:30、14:55、15:00 以及 next_open。
默认 next_open 总收益口径与主回测一致（毛收益，未扣费用）；费用影响在报告中单列。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from tail_close.analysis.stats import bootstrap_ci, newey_west_t
from tail_close.backtest.pipeline import (
    _adj_series,
    _daily_panel,
    _exit_prices_and_blocked,
    _limit_table_for,
    _load_minute_day,
    _minute_standardize,
    _pool_minute_frame,
    _pre_close,
    _round_limit,
    limit_rate,
)
from tail_close.data.corporate_actions import panel_adjustment_columns
from tail_close.data.limits import limit_series
from tail_close.data.sessions import board_of
from tail_close.data.tail_slice import extract_tail_slice
from tail_close.data.universe import build_tradable_pool
from tail_close.signals.definitions import run_signal

DEFAULT_EXIT_CLOCKS = ("09:35", "10:00", "10:30", "11:30", "14:55", "15:00")
DEFAULT_ST_DIR = Path(__file__).resolve().parents[3] / "data" / "metadata" / "st_table"


def _clock_price_frame(dataset, day: str, clocks: tuple[str, ...]) -> pd.DataFrame:
    """返回 index=clock, columns=security_id 的分钟收盘价表。"""
    fn = getattr(dataset, "load_minute_at_clocks", None)
    if callable(fn):
        df = fn(day, int(day[:4]), list(clocks))
    else:
        df = _minute_standardize(dataset.load_minute_day(day, int(day[:4])))
        df = df[df["timestamp"].dt.strftime("%H:%M").isin(set(clocks))]
    if df.empty:
        return pd.DataFrame(columns=list(clocks))
    df = df.copy()
    df["clock"] = df["timestamp"].dt.strftime("%H:%M")
    return df.pivot_table(index="clock", columns="security_id", values="close", aggfunc="last")


def _entry_blocked(entry_price: pd.Series, up_day: pd.Series, daily_day: pd.DataFrame, day: str) -> pd.Series:
    blocked = pd.Series(False, index=entry_price.index)
    for sid in entry_price.index:
        up = up_day.get(sid, float("nan"))
        if pd.isna(up) or float(up) <= 0:
            pre = _pre_close(daily_day, sid)
            if pd.notna(pre) and pre > 0:
                up = _round_limit(pre, limit_rate(board_of(sid), day))
        if pd.notna(up) and float(up) > 0:
            blocked.loc[sid] = float(entry_price.loc[sid]) >= float(up) - 1e-6
    return blocked


def run_decomposition(
    dataset,
    start: str,
    end: str,
    signal,
    top_n: int = 50,
    exit_clocks: tuple[str, ...] = DEFAULT_EXIT_CLOCKS,
    st_dir: Path | None = None,
    exclude_st: bool = True,
    drop_unknown_st: bool = False,
) -> pd.DataFrame:
    """逐候选记录收益分段；不使用未来信息选股，未来价格只用于事后标签。"""
    st_dir = Path(st_dir) if st_dir else DEFAULT_ST_DIR
    limit_dir = st_dir.parent / "limit_price"
    days = [d for d in dataset.daily_days() if start <= d <= end]
    limit_cache: dict = {}
    spec = signal if signal.top_n == top_n else type(signal)(
        name=signal.name, cutoff=signal.cutoff, weights=signal.weights, top_n=top_n
    )
    entry_label = (
        pd.Timestamp("2000-01-01") + pd.Timedelta(hours=spec.cutoff.hour, minutes=spec.cutoff.minute + 1)
    ).strftime("%H:%M")
    rows: list[dict] = []

    for i in range(1, len(days) - 1):
        day, prev_day, next_day = days[i], days[i - 1], days[i + 1]
        minute_day = _minute_standardize(_load_minute_day(dataset, day, int(day[:4])))
        tail = extract_tail_slice(minute_day)
        if tail.empty:
            continue
        daily_day = _daily_panel(dataset.load_daily_day(day))
        daily_prev = _daily_panel(dataset.load_daily_day(prev_day))
        daily_next = _daily_panel(dataset.load_daily_day(next_day))
        limit_table = _limit_table_for(limit_dir, day[:4], limit_cache)
        up_day, down_day = limit_series(limit_table, day, daily_day.index)

        pool_minute = _pool_minute_frame(dataset, minute_day, day, int(day[:4]), spec.cutoff_str)
        pool = build_tradable_pool(
            pool_minute, daily_day.reset_index(), st_dir, day,
            exclude_st=exclude_st, drop_unknown_st=drop_unknown_st, cutoff=spec.cutoff_str,
        ).set_index("security_id")
        eligible = pool["tradable"]
        sig = run_signal(tail, spec, eligible=eligible, prev_daily=daily_prev[["volume", "amount"]])
        selected = sig.index[sig["selected"] == 1].tolist()
        if not selected:
            continue

        entry_rows = tail[tail["timestamp"].dt.strftime("%H:%M") == entry_label].set_index("security_id")
        entry_px = entry_rows["close"].astype(float).reindex(selected)
        entry_vol = entry_rows["volume"].astype(float).reindex(selected) if "volume" in entry_rows.columns else None
        blocked = _entry_blocked(entry_px, up_day, daily_day, day)

        close_t_rows = tail[tail["timestamp"].dt.strftime("%H:%M") == "15:00"].set_index("security_id")["close"]
        close_t = close_t_rows.reindex(selected).astype(float)
        next_open = daily_next["open"].reindex(selected).astype(float)
        adj_t = _adj_series(daily_day)
        adj_n = _adj_series(daily_next)
        ratio, adj_valid, adj_status = panel_adjustment_columns(adj_t, adj_n, pd.Index(selected))

        clock_prices = _clock_price_frame(dataset, next_day, exit_clocks).reindex(columns=selected)

        for sid in selected:
            px_in = float(entry_px.get(sid, np.nan))
            vol = float(entry_vol.get(sid, np.nan)) if entry_vol is not None else 1.0
            reason = ""
            if pd.isna(px_in) or px_in <= 0:
                reason = "SKIP_NO_PRICE"
            elif pd.isna(vol) or vol <= 0:
                reason = "SKIP_NO_VOLUME"
            elif bool(blocked.get(sid, False)):
                reason = "SKIP_LIMIT_UP"
            ok = reason == ""
            row = {
                "trade_date": day,
                "security_id": sid,
                "signal": spec.name,
                "entry_price": px_in,
                "entry_ok": ok,
                "reject_reason": reason,
                "close_t": float(close_t.get(sid, np.nan)),
                "next_open": float(next_open.get(sid, np.nan)),
                "adj_ratio": float(ratio.get(sid, np.nan)),
                "adj_valid": bool(adj_valid.get(sid, False)),
                "adj_status": str(adj_status.get(sid, "")),
            }
            if ok:
                close_val = float(close_t.get(sid, np.nan))
                open_next = float(next_open.get(sid, np.nan))
                ratio_v = float(ratio.get(sid, np.nan))
                r_entry_close = close_val / px_in - 1.0 if close_val > 0 else np.nan
                r_close_open = open_next * ratio_v / close_val - 1.0 if close_val > 0 else np.nan
                total_open = open_next * ratio_v / px_in - 1.0 if open_next > 0 else np.nan
                row["r_entry_to_close"] = r_entry_close
                row["r_close_to_next_open"] = r_close_open
                row["total_to_next_open"] = total_open
                row["compound_error_next_open"] = (
                    (1.0 + r_entry_close) * (1.0 + r_close_open) - 1.0 - total_open
                )
                for clock in exit_clocks:
                    px_out = (
                        float(clock_prices.loc[clock, sid])
                        if clock in clock_prices.index and sid in clock_prices.columns
                        else np.nan
                    )
                    row[f"px_{clock}"] = px_out
                    if pd.notna(px_out) and px_out > 0 and open_next > 0:
                        r_open_exit = px_out / open_next - 1.0
                        total_exit = px_out * ratio_v / px_in - 1.0
                        row[f"r_next_open_to_{clock}"] = r_open_exit
                        row[f"total_to_{clock}"] = total_exit
                        row[f"compound_error_{clock}"] = (
                            (1.0 + r_entry_close) * (1.0 + r_close_open) * (1.0 + r_open_exit)
                            - 1.0 - total_exit
                        )
                    else:
                        row[f"r_next_open_to_{clock}"] = np.nan
                        row[f"total_to_{clock}"] = np.nan
                        row[f"compound_error_{clock}"] = np.nan
            rows.append(row)

    return pd.DataFrame(rows)


def summarize_decomposition(
    raw: pd.DataFrame,
    exit_clocks: tuple[str, ...] = DEFAULT_EXIT_CLOCKS,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (逐日等权序列, 指标汇总表)。汇总表每个区间一行，含 NW t 与块 bootstrap 区间。"""
    if raw.empty or "entry_ok" not in raw.columns:
        return pd.DataFrame(), pd.DataFrame()
    ok = raw[raw["entry_ok"]].copy()
    if ok.empty:
        return pd.DataFrame(), pd.DataFrame()
    metric_map = {
        "入场→收盘": "r_entry_to_close",
        "收盘→次日开盘": "r_close_to_next_open",
        "入场→次日开盘(复合)": "total_to_next_open",
        "次日开盘→09:35": "r_next_open_to_09:35",
        "入场→09:35(复合)": "total_to_09:35",
    }
    for c in exit_clocks:
        if f"r_next_open_to_{c}" not in metric_map:
            metric_map[f"次日开盘→{c}"] = f"r_next_open_to_{c}"
        if f"total_to_{c}" not in metric_map:
            metric_map[f"入场→{c}(复合)"] = f"total_to_{c}"

    daily = pd.DataFrame(index=sorted(ok["trade_date"].unique()))
    for label, col in metric_map.items():
        if col in ok.columns:
            daily[label] = ok.groupby("trade_date")[col].mean().reindex(daily.index)
    rows = []
    for label in daily.columns:
        s = daily[label].dropna()
        if s.empty:
            continue
        hac = newey_west_t(s)
        ci = bootstrap_ci(s, n_boot=1000, block=5, seed=0)
        rows.append({
            "interval": label,
            "n_days": int(len(s)),
            "daily_mean": float(s.mean()),
            "win_rate": float((s > 0).mean()),
            "nw_t": float(hac["t"]),
            "ci_lo": float(ci["lo"]),
            "ci_hi": float(ci["hi"]),
            "annualized_simple": float(s.mean() * 242),
        })
    summary = pd.DataFrame(rows)
    err_cols = [c for c in raw.columns if c.startswith("compound_error_")]
    if err_cols:
        max_err = float(ok[err_cols].abs().max().max())
        summary.attrs["max_compound_error"] = max_err
        summary.attrs["n_candidates"] = int(len(raw))
        summary.attrs["n_entry_ok"] = int(len(ok))
    return daily, summary
