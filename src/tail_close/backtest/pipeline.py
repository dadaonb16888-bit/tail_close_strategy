"""Phase 1 回测流水线：日线面板 → 股票池 → 尾盘信号 → 成交记账。

输入是任意实现了 `load_minute_day(day, year)` / `load_daily_day(day)` / `daily_days()`
的数据源（OfflineDataset，或测试用的合成数据源）。

口径（全部来自 docs/DATA_AUDIT.md 与 docs/PHASE1_DESIGN.md）：
- 信号时点：S1=14:30 / S2=14:45 / S3=14:55（bar 标签 = 区间结束）；
- 买入：信号时点之后**下一根** bar 的收盘价（14:31 / 14:46 / 14:56），不偷用信号时点的价；
- 卖出：T+1 日线开盘价（规则可配）；
- 涨停买不到 → 跳过；T+1 跌停/停牌/无价 → 由 PortfolioLedger 逐日顺延直到卖出或回测结束；
- 前复权价格绝不用于成交价：所有成交价均为不复权原始价（数据源本身是不复权价）。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from tail_close.backtest.engine import CostModel
from tail_close.backtest.ledger import PortfolioLedger, daily_summary_from_trades
from tail_close.data.limits import limit_series, load_limit_table
from tail_close.data.listing import load_listing_table, new_listing_mask
from tail_close.data.market_cap import float_mv_series, load_mktcap_table
from tail_close.data.sessions import Board, board_of
from tail_close.data.tail_slice import extract_tail_slice
from tail_close.data.universe import build_tradable_pool
from tail_close.signals.definitions import SignalSpec, run_signal

# 涨跌停幅度（用于"买不到/卖不出"判定）
def limit_rate(board: Board, trade_date: str) -> float:
    if board is Board.CHINEXT:
        # 创业板 2020-08-24 起 20%，之前 10%
        return 0.20 if trade_date >= "20200824" else 0.10
    if board is Board.STAR:
        return 0.20
    return 0.10


def _round_limit(pre_close: float, rate: float) -> float:
    return round(pre_close * (1 + rate) + 1e-8, 2)


def _pre_close(daily: pd.DataFrame, sid: str, pct_unit: str = "decimal") -> float:
    """取前收盘价：优先 pre_close 列，否则按显式单位的 pct_chg 反推。

    `pct_chg` 单位必须显式指定，禁止再用数值绝对值猜单位（R11）：
    - "decimal"：0.01 表示 +1%（本机日线数据契约）；
    - "percent"：1.0 表示 +1%。
    """
    if sid not in daily.index:
        return float("nan")
    row = daily.loc[sid]
    if "pre_close" in daily.columns and pd.notna(row["pre_close"]):
        return float(row["pre_close"])
    if "pct_chg" in daily.columns and pd.notna(row["pct_chg"]):
        if pct_unit == "percent":
            pct = float(row["pct_chg"]) / 100.0
        elif pct_unit == "decimal":
            pct = float(row["pct_chg"])
        else:
            raise ValueError(f"未知 pct_unit: {pct_unit!r}，只支持 decimal/percent")
        if pct <= -1.0:
            return float("nan")
        return float(row["close"]) / (1.0 + pct)
    return float("nan")


@dataclass
class BacktestConfig:
    start: str
    end: str
    signal: SignalSpec
    top_n: int = 50
    exit_rule: str = "next_open"   # next_open | next_close
    capital: float = 1_000_000.0
    exclude_st: bool = True
    drop_unknown_st: bool = False
    use_limit_table: bool = True       # 有 data/metadata/limit_price 时用真实涨跌停价
    min_listing_days: int | None = None  # 上市不足 N 个交易日的新股剔除（需 listing.parquet；默认不过滤）
    size_neutral: bool = False         # 打分前做 板块×市值 中性化（有 mktcap 表用 float_mv，否则仅板块）
    cash_constrained: bool = False     # True：单一现金账户约束；False：每笔独立定额（默认）
    max_participation: float | None = 0.10  # 单笔最多吃掉入场分钟成交量的比例（volume=股）
    cost: CostModel = field(default_factory=CostModel)


@dataclass
class BacktestResult:
    trades: pd.DataFrame
    daily: pd.DataFrame  # 每天组合汇总（逐笔口径）
    nav: pd.DataFrame | None = None  # 现金约束账户的逐日净值


def _cutoff_price(tail: pd.DataFrame, cutoff: str) -> pd.Series:
    """截止时点可见的最后成交价（用于当时可知的市值，不读当日收盘价）。"""
    if tail.empty or "timestamp" not in tail.columns:
        return pd.Series(dtype="float64")
    clocks = tail["timestamp"].dt.strftime("%H:%M")
    vis = tail[clocks <= cutoff].sort_values(["security_id", "timestamp"])
    if vis.empty:
        return pd.Series(dtype="float64")
    return vis.groupby("security_id", sort=False)["close"].last().astype(float)


def _load_minute_day(dataset, day: str, year: int) -> pd.DataFrame:
    """优先使用数据源的尾盘快速读取；不支持的合成/其他数据源回退标准接口。"""
    fn = getattr(dataset, "load_minute_tail", None)
    if callable(fn):
        return fn(day, year)
    return dataset.load_minute_day(day, year)


def _has_morning_data(minute_day: pd.DataFrame) -> bool:
    if minute_day.empty or "timestamp" not in minute_day.columns:
        return False
    ts = pd.to_datetime(minute_day["timestamp"])
    mins = ts.dt.hour * 60 + ts.dt.minute
    return bool(mins.min() <= 9 * 60 + 35)


def _pool_minute_frame(dataset, minute_day: pd.DataFrame, day: str, year: int, cutoff: str) -> pd.DataFrame:
    """为股票池停牌判定提供「截至 cutoff 的可见累计成交量」数据。

    若已有的 minute_day 已是全天数据（含早盘）直接复用；若只是尾盘切片且数据源支持
    `load_minute_prefix`，则加载 09:30..cutoff 前缀数据；否则返回尾盘切片并由
    build_tradable_pool 显式标记 volume_window_complete=False（零量保守判停牌）。
    """
    if _has_morning_data(minute_day):
        return minute_day
    fn = getattr(dataset, "load_minute_prefix", None)
    if callable(fn):
        try:
            prefix = fn(day, year, cutoff)
        except TypeError:
            prefix = fn(day, year, end_clock=cutoff)
        return _minute_standardize(prefix)
    return minute_day


def _daily_panel(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [c.lower() for c in out.columns]
    if "security_id" not in out.columns:
        for cand in ("ts_code", "code", "symbol"):
            if cand in out.columns:
                out = out.rename(columns={cand: "security_id"})
                break
    out["security_id"] = out["security_id"].astype(str)
    return out.drop_duplicates(subset=["security_id"]).set_index("security_id")


def _minute_standardize(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out.columns = [c.lower() for c in out.columns]
    if "timestamp" not in out.columns and "date" in out.columns:
        out = out.rename(columns={"date": "timestamp"})
    out["timestamp"] = pd.to_datetime(out["timestamp"])
    if "trade_date" not in out.columns:
        out["trade_date"] = out["timestamp"].dt.strftime("%Y%m%d")
    out["trade_date"] = out["trade_date"].astype(str)
    if "security_id" not in out.columns:
        for cand in ("ts_code", "code", "symbol"):
            if cand in out.columns:
                out = out.rename(columns={cand: "security_id"})
                break
    out["security_id"] = out["security_id"].astype(str)
    out["board"] = out["security_id"].map(lambda s: board_of(s).value)
    return out


def _exit_volumes(dataset, day, exit_col, minute_day=None):
    """以 09:30 合并 bar / 15:00 bar 成交量作容量代理，不使用全日总量。
    缺失、重复标签均不可确认成交。09:30 不是纯竞价量。
    """
    label = "09:30" if exit_col == "open" else "15:00"
    bars = minute_day
    if bars is None or bars.empty or not (bars["timestamp"].dt.strftime("%H:%M") == label).any():
        fn = getattr(dataset, "load_minute_at_clocks", None)
        try:
            raw = fn(day, int(day[:4]), [label]) if callable(fn) else dataset.load_minute_day(day, int(day[:4]))
            bars = _minute_standardize(raw) if not raw.empty else raw
        except (FileNotFoundError, KeyError):
            return pd.Series(dtype=float)
    if bars.empty or "volume" not in bars:
        return pd.Series(dtype=float)
    rows = bars[bars["timestamp"].dt.strftime("%H:%M") == label]
    rows = rows.drop_duplicates("security_id", keep=False)
    return pd.to_numeric(rows.set_index("security_id")["volume"], errors="coerce")


def _exit_prices_and_blocked(
    daily: pd.DataFrame,
    exit_col: str,
    day: str,
    down_limits: pd.Series | None = None,
) -> tuple[pd.Series, pd.Series]:
    """给定某日日线面板，返回（卖出价, 是否跌停/不可卖）。

    down_limits: 真实跌停价（来自 limit_price 表）；缺失时回退「前收 × (1−幅度)」近似。
    """
    exit_price = daily[exit_col].astype(float) if exit_col in daily.columns else pd.Series(dtype=float)
    exit_blocked = pd.Series(False, index=exit_price.index)
    for sid in exit_price.index:
        dl = down_limits.get(sid, float("nan")) if down_limits is not None else float("nan")
        if pd.notna(dl) and float(dl) > 0:
            exit_blocked.loc[sid] = float(exit_price.loc[sid]) <= float(dl) + 1e-6
            continue
        pre = _pre_close(daily, sid)
        if pd.notna(pre) and pre > 0:
            down = _round_limit(pre, -limit_rate(board_of(sid), day))
            exit_blocked.loc[sid] = float(exit_price.loc[sid]) <= down + 1e-6
    return exit_price, exit_blocked


def _adj_series(daily: pd.DataFrame) -> pd.Series | None:
    if "adj_factor" in daily.columns:
        s = pd.to_numeric(daily["adj_factor"], errors="coerce").astype(float)
        return s.where(s > 0)
    return None


def _limit_table_for(limit_dir: Path, year: str, cache: dict) -> pd.DataFrame | None:
    if year in cache:
        return cache[year]
    try:
        cache[year] = load_limit_table(limit_dir, year)
    except FileNotFoundError:
        cache[year] = None
    return cache[year]


def _mktcap_table_for(mktcap_dir: Path, year: str, cache: dict) -> pd.DataFrame | None:
    if year in cache:
        return cache[year]
    try:
        cache[year] = load_mktcap_table(mktcap_dir, year)
    except FileNotFoundError:
        cache[year] = None
    return cache[year]


def run_backtest(
    dataset,
    config: BacktestConfig,
    st_dir: Path | None = None,
    limit_dir: Path | None = None,
    mktcap_dir: Path | None = None,
) -> BacktestResult:
    days = [d for d in dataset.daily_days() if config.start <= d <= config.end]
    spec = replace(config.signal, top_n=config.top_n)
    exit_col = "open" if config.exit_rule == "next_open" else "close"
    ledger = PortfolioLedger(
        config.cost,
        initial_cash=config.capital if config.cash_constrained else None,
        max_participation=config.max_participation,
    )

    if st_dir is None:
        st_dir = Path(__file__).resolve().parents[3] / "data" / "metadata" / "st_table"
    st_dir = Path(st_dir)
    if limit_dir is None:
        limit_dir = st_dir.parent / "limit_price"
    if mktcap_dir is None:
        mktcap_dir = st_dir.parent / "mktcap"
    limit_cache: dict = {}
    mktcap_cache: dict = {}

    listing = None
    if config.min_listing_days:
        try:
            listing = load_listing_table(st_dir.parent)
        except FileNotFoundError:
            listing = None

    for i in range(1, len(days) - 1):
        day = days[i]
        prev_day = days[i - 1]

        minute_day = _minute_standardize(_load_minute_day(dataset, day, int(day[:4])))
        daily_day = _daily_panel(dataset.load_daily_day(day))
        daily_prev = _daily_panel(dataset.load_daily_day(prev_day))

        limit_table = _limit_table_for(limit_dir, day[:4], limit_cache) if config.use_limit_table else None
        up_day, down_day = limit_series(limit_table, day, daily_day.index)
        exit_price, exit_blocked = _exit_prices_and_blocked(daily_day, exit_col, day, down_day)
        adj_day = _adj_series(daily_day)

        # next_open 在当日开盘卖出，早于 14:31 入场；next_close 在 15:00 卖出，
        # 必须等 14:31 入场完成后再卖，不能提前预支收盘回款。
        if config.exit_rule != "next_close":
            ledger.try_close(day, exit_price, exit_blocked, exit_adj=adj_day, exit_volume=_exit_volumes(dataset, day, exit_col, minute_day))

        tail = extract_tail_slice(minute_day)
        if not tail.empty:
            pool_minute = _pool_minute_frame(dataset, minute_day, day, int(day[:4]), spec.cutoff_str)
            pool = build_tradable_pool(
                pool_minute, daily_day.reset_index(), st_dir, day,
                exclude_st=config.exclude_st, drop_unknown_st=config.drop_unknown_st,
                cutoff=spec.cutoff_str,
            )
            eligible = pool.set_index("security_id")["tradable"]
            if config.min_listing_days and listing is not None:
                new_mask = new_listing_mask(listing, days, day, config.min_listing_days)
                mask = new_mask.reindex(eligible.index).fillna(True).astype(bool)
                eligible = eligible & ~mask

            prev_daily_vol = daily_prev[["volume", "amount"]].copy()

            neutral_context = None
            if config.size_neutral:
                neutral_context = pd.DataFrame({"board": pool.set_index("security_id")["board"]})
                mktcap_tab = _mktcap_table_for(mktcap_dir, day[:4], mktcap_cache)
                if mktcap_tab is not None:
                    cutoff_px = _cutoff_price(tail, spec.cutoff_str).reindex(neutral_context.index)
                    neutral_context["float_mv"] = float_mv_series(mktcap_tab, day, cutoff_px, neutral_context.index)

            sig = run_signal(tail, spec, eligible=eligible, prev_daily=prev_daily_vol, neutral_context=neutral_context)
            selected = sig.index[sig["selected"] == 1].tolist()
        else:
            selected = []

        if selected:
            entry_label = (
                datetime(2000, 1, 1, config.signal.cutoff.hour, config.signal.cutoff.minute)
                + timedelta(minutes=1)
            ).strftime("%H:%M")
            entry_rows = tail[tail["timestamp"].dt.strftime("%H:%M") == entry_label].set_index("security_id")
            entry_price = entry_rows["close"].astype(float)
            entry_volume = entry_rows["volume"].astype(float) if "volume" in entry_rows.columns else None

            up_limits = up_day.reindex(entry_price.index)
            entry_blocked = pd.Series(False, index=entry_price.index)
            for sid in entry_price.index:
                up = up_limits.get(sid, float("nan"))
                if pd.isna(up) or float(up) <= 0:
                    pre_close = _pre_close(daily_day, sid)
                    if pd.notna(pre_close) and pre_close > 0:
                        up = _round_limit(pre_close, limit_rate(board_of(sid), day))
                if pd.notna(up) and float(up) > 0:
                    entry_blocked.loc[sid] = float(entry_price.loc[sid]) >= float(up) - 1e-6

            if config.cash_constrained:
                budget = max(ledger.cash, 0.0) / len(selected)
            else:
                budget = config.capital / len(selected)
            ledger.open_positions(
                day, selected, entry_price, entry_blocked, budget,
                entry_volume=entry_volume, entry_adj=adj_day,
            )

        if config.exit_rule == "next_close":
            ledger.try_close(day, exit_price, exit_blocked, exit_adj=adj_day, exit_volume=_exit_volumes(dataset, day, exit_col, minute_day))

        ledger.record_nav(day, daily_day["close"] if "close" in daily_day.columns else None)

    # 最后一个交易日：只尝试卖出，不再开新仓
    if len(days) >= 3:
        last_day = days[-1]
        daily_last = _daily_panel(dataset.load_daily_day(last_day))
        limit_table_last = _limit_table_for(limit_dir, last_day[:4], limit_cache) if config.use_limit_table else None
        _, down_last = limit_series(limit_table_last, last_day, daily_last.index)
        exit_price, exit_blocked = _exit_prices_and_blocked(daily_last, exit_col, last_day, down_last)
        ledger.try_close(last_day, exit_price, exit_blocked, exit_adj=_adj_series(daily_last), exit_volume=_exit_volumes(dataset, last_day, exit_col))
        ledger.record_nav(last_day, daily_last["close"] if "close" in daily_last.columns else None)

    ledger.mark_open_at_end()
    trades_df = ledger.to_frame()
    daily_df = daily_summary_from_trades(trades_df)
    return BacktestResult(trades=trades_df, daily=daily_df, nav=ledger.nav_frame())
