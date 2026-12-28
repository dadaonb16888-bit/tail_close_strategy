"""可交易股票池：剔除北交所 / ST / 停牌填充 / 日线缺失。

## ST 判定口径（实测结论，见 docs/DATA_AUDIT.md §7.5）
- **不能用股票名称**：单票 CSV 的名称是静态快照，会把 `*ST艾格(退)` 回填到 2018-2021 全部行。
- **主板用涨跌停幅度**：ST 为 ±5%，普通主板 ±10%（逐日精确，1991~2025-12-31）。
- **2026 年用横截面 `是否ST` 字段**（全板块）。
- **创业板/科创板 2025 年前不可判定**（同为 20% 涨跌幅），标记 `st_known=False`，
  默认保留但显式计数，绝不静默当非 ST，也不整块砍掉。
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pandas as pd

from tail_close.data.sessions import IN_SCOPE_BOARDS, Board, board_of, expected_time_labels

def _clock_minutes(clock: str) -> int:
    h, m = clock.split(":")
    return int(h) * 60 + int(m)

MAIN_BOARDS = {Board.SH_MAIN.value, Board.SZ_MAIN.value}


def st_from_limit(pre_close: float, up_limit: float, board: str) -> tuple[bool, bool]:
    """返回 (is_st, st_known)。主板：5% = ST；10% = 非 ST；其余未知。"""
    if not pre_close or not up_limit or pre_close <= 0:
        return False, False
    ratio = up_limit / pre_close - 1
    if board in MAIN_BOARDS:
        if abs(ratio - 0.05) < 0.005:
            return True, True
        if abs(ratio - 0.10) < 0.005:
            return False, True
        return False, False
    return False, False


def build_st_table(zip_path: Path, out_dir: Path) -> dict:
    """从单票全量日线（含 当日涨停价）生成按年分区的 ST 表。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    z = zipfile.ZipFile(zip_path)
    buckets: dict[str, list[pd.DataFrame]] = {}
    n_files = 0
    for member in z.namelist():
        if not member.endswith(".csv"):
            continue
        raw = z.read(member)
        df = None
        for enc in ("utf-8-sig", "gbk"):
            try:
                df = pd.read_csv(
                    io.BytesIO(raw),
                    encoding=enc,
                    usecols=["股票代码", "交易日", "前收盘价", "当日涨停价"],
                    dtype={"股票代码": str},
                )
                break
            except (UnicodeDecodeError, UnicodeError):
                continue
        if df is None or df.empty:
            continue
        n_files += 1
        df = df.rename(
            columns={
                "股票代码": "security_id",
                "交易日": "trade_date",
                "前收盘价": "pre_close",
                "当日涨停价": "up_limit",
            }
        )
        df["trade_date"] = df["trade_date"].astype(str).str.replace("-", "", regex=False)
        df["board"] = df["security_id"].map(lambda s: board_of(s).value)
        flags = [st_from_limit(p, u, b) for p, u, b in zip(df["pre_close"], df["up_limit"], df["board"])]
        df["is_st"] = [f[0] for f in flags]
        df["st_known"] = [f[1] for f in flags]
        for year, part in df.groupby(df["trade_date"].str[:4]):
            buckets.setdefault(year, []).append(
                part[["trade_date", "security_id", "board", "is_st", "st_known"]]
            )
    stats = {"files": n_files, "years": {}}
    for year, parts in sorted(buckets.items()):
        table = pd.concat(parts, ignore_index=True).drop_duplicates(subset=["trade_date", "security_id"])
        table.to_parquet(out_dir / f"year={year}.parquet", index=False)
        stats["years"][year] = {
            "rows": int(len(table)),
            "st_rows": int(table["is_st"].sum()),
            "known_rows": int(table["st_known"].sum()),
        }
    return stats


def build_st_table_from_cross_section(csv_dir: Path, out_dir: Path) -> dict:
    """从金玥每日横截面读取 `是否ST`，写 2026 年分区表（全板块可用）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    n = 0
    for p in sorted(csv_dir.glob("*_金玥数据.csv")):
        m = re.search(r"(\d{4}-\d{2}-\d{2})", p.name)
        if not m:
            continue
        day = m.group(1).replace("-", "")
        df = pd.read_csv(p, encoding="utf-8-sig", dtype={"代码": str})
        code = df["代码"].str.zfill(6)
        suffix = code.map(lambda c: ".SH" if c.startswith(("6", "9")) else ".SZ")
        rows.append(
            pd.DataFrame(
                {
                    "trade_date": day,
                    "security_id": code + suffix,
                    "board": (code + suffix).map(lambda s: board_of(s).value),
                    "is_st": df["是否ST"].astype(str).str.strip().eq("是"),
                    "st_known": True,
                }
            )
        )
        n += 1
    if not rows:
        return {"files": 0}
    table = pd.concat(rows, ignore_index=True)
    year = table["trade_date"].str[:4].iloc[0]
    path = out_dir / f"year={year}.parquet"
    if path.exists():
        old = pd.read_parquet(path)
        table = pd.concat([old, table], ignore_index=True).drop_duplicates(
            subset=["trade_date", "security_id"], keep="last"
        )
    table.to_parquet(path, index=False)
    return {
        "files": n,
        "rows": int(len(table)),
        "st_rows": int(table["is_st"].sum()),
        "dates": int(table["trade_date"].nunique()),
    }


def load_st_table(out_dir: Path, year: int | str) -> pd.DataFrame:
    path = Path(out_dir) / f"year={year}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少 ST 表 {path}")
    return pd.read_parquet(path)


def st_securities(out_dir: Path, trade_date: str) -> set[str]:
    table = load_st_table(out_dir, str(trade_date)[:4])
    sub = table[table["trade_date"] == str(trade_date)]
    return set(sub.loc[sub["is_st"], "security_id"])


def suspension_flags(
    minute_day: pd.DataFrame,
    expected_bars: int = 241,
    cutoff: str | None = None,
) -> pd.DataFrame:
    """按 security_id 汇总截止时点前可见 bar 与成交量，识别停牌填充 bar。

    盘中股票池不得读取收盘集合竞价（15:00）或 cutoff 之后的成交量；
    因此只统计截至 `cutoff`（默认剔除 15:00 bar；无时间戳时剔除每组末行）的可见 bar。
    返回 `volume_asof`（截至信号时点的累计成交量）与 `volume_window_complete`
    （单只证券时段网格完整且无重复；仅尾盘切片时为 False，零量停牌判定需显式披露）。
    """
    empty_cols = ["security_id", "bars", "volume", "volume_asof", "suspended", "volume_window_complete"]
    if minute_day.empty:
        return pd.DataFrame(columns=empty_cols)
    df = minute_day
    expected = set()
    if "timestamp" in df.columns:
        ts = pd.to_datetime(df["timestamp"])
        mins = ts.dt.hour * 60 + ts.dt.minute
        if ts.dt.normalize().nunique() != 1:
            raise ValueError("suspension_flags requires one session")
        end = _clock_minutes(cutoff) if cutoff else 899
        expected = {t.hour * 60 + t.minute for t in expected_time_labels(Board.SH_MAIN)
                    if t.hour * 60 + t.minute <= end}
        df = df.assign(_clock=mins.where(mins.isin(expected) & ts.eq(ts.dt.floor("min"))))
        if cutoff is not None:
            df = df[mins <= _clock_minutes(cutoff)]
        else:
            # 15:00 bar 是收盘集合竞价撮合结果，盘中不可知
            df = df[mins < 15 * 60]
    elif len(df) and "security_id" in df.columns:
        # 无时间戳的合成/简化输入：每个证券最后一行视为收盘 bar，不用于盘中停牌判定
        df = df.iloc[:-1] if len(df) == expected_bars else df.groupby("security_id", sort=False).head(-1)
    if df.empty:
        return pd.DataFrame(columns=empty_cols)
    g = (
        df.assign(volume=pd.to_numeric(df["volume"], errors="coerce").fillna(0))
        .groupby("security_id")
        .agg(bars=("volume", "size"), volume=("volume", "sum"))
        .reset_index()
    )
    g["volume_asof"] = g["volume"]
    g["suspended"] = g["volume_asof"] <= 0
    g["volume_window_complete"] = False
    if expected:
        counts = df.groupby("security_id")["_clock"].nunique()
        g["volume_window_complete"] = (g["bars"] == len(expected)) & (
            g["security_id"].map(counts) == len(expected)
        )
    return g


def build_tradable_pool(
    minute_day: pd.DataFrame,
    daily_day: pd.DataFrame,
    st_dir: Path,
    trade_date: str,
    exclude_st: bool = True,
    drop_unknown_st: bool = False,
    cutoff: str | None = None,
) -> pd.DataFrame:
    """生成当日截止时点可知的可交易池。每一步都可追溯，不做静默假设。"""
    flags = suspension_flags(minute_day, cutoff=cutoff)
    daily_ids = set(daily_day["security_id"])
    pool = flags[flags["security_id"].map(lambda s: board_of(s) in IN_SCOPE_BOARDS)].copy()
    pool["board"] = pool["security_id"].map(lambda s: board_of(s).value)
    pool["in_daily"] = pool["security_id"].isin(daily_ids)
    # 严格只用截至 cutoff 的分钟累计成交量判定停牌：
    # 不再读取当日最终日线成交量来“解锁”停牌（那会引入截止后的未来信息）。
    # 输入仅含尾盘切片时，volume_window_complete=False 显式标记；零量按停牌保守处理。
    pool["suspended"] = pool["volume_asof"].isna() | (pd.to_numeric(pool["volume_asof"], errors="coerce") <= 0)
    pool["suspended_basis"] = ""
    pool.loc[pool["suspended"] & ~pool["volume_window_complete"].astype(bool), "suspended_basis"] = "zero_volume_window_incomplete"
    pool.loc[pool["suspended"] & pool["volume_window_complete"].astype(bool), "suspended_basis"] = "zero_volume_asof_cutoff"
    pool["is_st"] = False
    pool["st_known"] = False
    if exclude_st:
        try:
            table = load_st_table(st_dir, str(trade_date)[:4])
            sub = table[table["trade_date"] == str(trade_date)].set_index("security_id")
            pool["is_st"] = pool["security_id"].map(sub["is_st"]).fillna(False).astype(bool)
            pool["st_known"] = pool["security_id"].map(sub["st_known"]).fillna(False).astype(bool)
        except FileNotFoundError:
            pass
    pool["tradable"] = (~pool["suspended"]) & pool["in_daily"] & (~pool["is_st"])
    if drop_unknown_st:
        pool["tradable"] &= pool["st_known"]
    return pool


def strict_pool_coverage_by_year_board(panel: pd.DataFrame) -> pd.DataFrame:
    """严格 ST 池逐年 × 交易板块覆盖分层披露。

    输入为长表（至少含 trade_date/board/tradable/is_st/st_known），通常为 eval panel。
    输出明确每个板块的原始分母 raw，以及：
      known_st_rows / st_excluded（已知 ST 剔除）
      unknown_st_rows（ST 未知剔除）
      other_excluded（已知非 ST 但因停牌/日线缺失等被剔除）
      final_tradable（最终可选）
    满足 raw = st_excluded + unknown_st_rows + other_excluded + final_tradable。
    """
    req = {"trade_date", "board", "tradable", "is_st", "st_known"}
    missing = req - set(panel.columns)
    if missing:
        raise KeyError(f"覆盖分层披露缺少列: {sorted(missing)}")
    if panel.empty:
        return pd.DataFrame(columns=[
            "year", "board", "raw", "known_st_rows", "st_excluded", "unknown_st_rows",
            "other_excluded", "final_tradable", "denominator", "tradable_share",
        ])
    d = panel[list(req)].copy()
    d["year"] = d["trade_date"].astype(str).str[:4]
    d["tradable"] = d["tradable"].fillna(False).astype(bool)
    d["is_st"] = d["is_st"].fillna(False).astype(bool)
    d["st_known"] = d["st_known"].fillna(False).astype(bool)
    rows = []
    for (year, board), g in d.groupby(["year", "board"], sort=True):
        raw = int(len(g))
        known = int(g["st_known"].sum())
        st_excl = int((g["is_st"] & g["st_known"]).sum())
        unknown = int((~g["st_known"]).sum())
        final = int(g["tradable"].sum())
        other = int((g["st_known"] & ~g["is_st"] & ~g["tradable"]).sum())
        # 若严格池规则被破坏（未知 ST 仍可交易），other 可能为负，仍如实披露
        rows.append({
            "year": year, "board": board, "raw": raw, "known_st_rows": known,
            "st_excluded": st_excl, "unknown_st_rows": unknown,
            "other_excluded": other, "final_tradable": final,
            "denominator": "raw_rows", "tradable_share": (final / raw) if raw else float("nan"),
        })
    return pd.DataFrame(rows)


def summarize_pool(pool: pd.DataFrame) -> dict:
    out = {
        "in_scope": int(len(pool)),
        "suspended_filled": int(pool["suspended"].sum()),
        "missing_in_daily": int((~pool["in_daily"]).sum()),
        "st_excluded": int(pool["is_st"].sum()),
        "st_unknown": int((~pool["st_known"]).sum()),
        "tradable": int(pool["tradable"].sum()),
    }
    if "volume_window_complete" in pool.columns:
        out["volume_window_incomplete"] = int((~pool["volume_window_complete"].astype(bool)).sum())
    return out
