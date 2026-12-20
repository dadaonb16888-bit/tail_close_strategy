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

from tail_close.data.sessions import IN_SCOPE_BOARDS, Board, board_of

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
    """
    if minute_day.empty:
        return pd.DataFrame(columns=["security_id", "bars", "volume", "suspended"])
    df = minute_day
    if "timestamp" in df.columns:
        ts = pd.to_datetime(df["timestamp"])
        mins = ts.dt.hour * 60 + ts.dt.minute
        if cutoff is not None:
            df = df[mins <= _clock_minutes(cutoff)]
        else:
            # 15:00 bar 是收盘集合竞价撮合结果，盘中不可知
            df = df[mins < 15 * 60]
    elif len(df) and "security_id" in df.columns:
        # 无时间戳的合成/简化输入：每个证券最后一行视为收盘 bar，不用于盘中停牌判定
        df = df.iloc[:-1] if len(df) == expected_bars else df.groupby("security_id", sort=False).head(-1)
    if df.empty:
        return pd.DataFrame(columns=["security_id", "bars", "volume", "suspended"])
    g = (
        df.assign(volume=pd.to_numeric(df["volume"], errors="coerce").fillna(0))
        .groupby("security_id")
        .agg(bars=("volume", "size"), volume=("volume", "sum"))
        .reset_index()
    )
    g["suspended"] = g["volume"] == 0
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
    # 真实数据里停牌整行从日线缺失；若日线提供成交量，则以“分钟零量且日线零量/缺失”判停牌，
    # 避免仅加载尾盘切片时把只在早盘成交的股票误判为全天停牌。
    if "volume" in daily_day.columns:
        dv = pd.to_numeric(
            daily_day.drop_duplicates("security_id").set_index("security_id")["volume"], errors="coerce"
        )
        dvol = pool["security_id"].map(dv)
        pool["suspended"] = pool["suspended"] & (dvol.fillna(0) <= 0)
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


def summarize_pool(pool: pd.DataFrame) -> dict:
    return {
        "in_scope": int(len(pool)),
        "suspended_filled": int(pool["suspended"].sum()),
        "missing_in_daily": int((~pool["in_daily"]).sum()),
        "st_excluded": int(pool["is_st"].sum()),
        "st_unknown": int((~pool["st_known"]).sum()),
        "tradable": int(pool["tradable"].sum()),
    }