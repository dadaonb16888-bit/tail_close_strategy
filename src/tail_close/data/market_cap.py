"""市值 / 流通股本表：从金玥每日横截面 CSV（含 流通股本（股）、总市值（元））生成按年分区的表。

用途：
- 因子面板的市值中性化（`float_mv = 流通股本 × 当日收盘价`）；
- 目前只有 2026 年横截面有这些字段 → 历史年份没有市值，中性化退化为「仅板块」并显式记录。

输出：{out_dir}/year=YYYY.parquet  列：trade_date, security_id, float_shares, total_mv
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from tail_close.data.sessions import in_scope

MKTCAP_COLUMNS = ["trade_date", "security_id", "float_shares", "total_mv"]


def _find_col(df: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    for c in candidates:
        if c in df.columns:
            return c
    for c in df.columns:
        for cand in candidates:
            if cand.rstrip("（元股）") in str(c):
                return c
    return None


def build_mktcap_table_from_cross_section(csv_dir: Path, out_dir: Path) -> dict:
    csv_dir = Path(csv_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(csv_dir.glob("*_金玥数据.csv")) or sorted(csv_dir.glob("*.csv"))
    rows = []
    n = 0
    for p in files:
        m = re.search(r"(\d{4})[-_]?(\d{2})[-_]?(\d{2})", p.name)
        if not m:
            continue
        day = f"{m.group(1)}{m.group(2)}{m.group(3)}"
        try:
            df = pd.read_csv(p, encoding="utf-8-sig", dtype={"代码": str})
        except Exception:
            continue
        code_col = _find_col(df, ("代码", "证券代码", "股票代码"))
        if code_col is None:
            continue
        code = df[code_col].astype(str).str.zfill(6)
        suffix = code.map(lambda c: ".SH" if c.startswith("6") else ".SZ")
        sid = code + suffix
        out = pd.DataFrame({"trade_date": day, "security_id": sid})
        fs_col = _find_col(df, ("流通股本（股）", "流通股本(股)", "流通股本"))
        tm_col = _find_col(df, ("总市值（元）", "总市值(元)", "总市值"))
        out["float_shares"] = pd.to_numeric(df[fs_col], errors="coerce") if fs_col else float("nan")
        out["total_mv"] = pd.to_numeric(df[tm_col], errors="coerce") if tm_col else float("nan")
        out = out[out["security_id"].map(in_scope)]
        rows.append(out[MKTCAP_COLUMNS])
        n += 1

    if not rows:
        return {"files": 0, "rows": 0, "dates": 0}
    table = pd.concat(rows, ignore_index=True).drop_duplicates(subset=["trade_date", "security_id"])
    for year, part in table.groupby(table["trade_date"].str[:4]):
        part.to_parquet(out_dir / f"year={year}.parquet", index=False)
    return {"files": n, "rows": int(len(table)), "dates": int(table["trade_date"].nunique())}


def load_mktcap_table(out_dir: Path, year: int | str) -> pd.DataFrame:
    path = Path(out_dir) / f"year={year}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少市值表 {path}")
    return pd.read_parquet(path)


def float_mv_series(
    table: pd.DataFrame | None,
    trade_date: str,
    close: pd.Series,
    security_ids=None,
) -> pd.Series:
    """float_mv = 流通股本 × 当日收盘价；index = security_ids（缺失为 NaN）。"""
    ids = pd.Index(list(security_ids)) if security_ids is not None else close.index
    if table is None or table.empty:
        return pd.Series(float("nan"), index=ids, dtype="float64")
    sub = table[table["trade_date"].astype(str) == str(trade_date)].set_index("security_id")
    fs = sub["float_shares"].reindex(ids).astype(float)
    px = close.reindex(ids).astype(float)
    return fs * px