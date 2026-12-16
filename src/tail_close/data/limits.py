"""涨跌停价表：从单票全量 CSV（含 当日涨停价）生成按年分区的精确涨停/跌停价。

为什么需要：
- 回测里"涨停买不到 / 跌停卖不出"必须用**交易所真实涨跌停价**判定；
- Phase 1 骸架用「前收 × (1±幅度) 四舍五入」近似，创业板/科创板历史规则、四舍五入细节都会出偏差；
- 单票全量 CSV 里有逐日的 `前收盘价` 与 `当日涨停价` → 直接落表，回测优先读表，读不到才回退近似。

输出：{out_dir}/year=YYYY.parquet  列：trade_date, security_id, pre_close, up_limit, down_limit
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pandas as pd

from tail_close.data.sessions import board_of, in_scope

LIMIT_COLUMNS = ["trade_date", "security_id", "pre_close", "up_limit", "down_limit"]


def build_limit_table(zip_path: Path, out_dir: Path) -> dict:
    """遍历单票全量 CSV zip，生成按年分区的涨跌停价表。"""
    zip_path = Path(zip_path)
    out_dir = Path(out_dir)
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
        df = df[df["security_id"].map(in_scope)]
        df["pre_close"] = pd.to_numeric(df["pre_close"], errors="coerce")
        df["up_limit"] = pd.to_numeric(df["up_limit"], errors="coerce")
        df = df.dropna(subset=["pre_close", "up_limit"])
        df = df[(df["pre_close"] > 0) & (df["up_limit"] > 0)]
        if df.empty:
            continue
        # 跌停价 = 前收 − (涨停价 − 前收)，按分四舍五入
        df["down_limit"] = (df["pre_close"] - (df["up_limit"] - df["pre_close"])).round(2)
        for year, part in df.groupby(df["trade_date"].str[:4]):
            buckets.setdefault(year, []).append(part[LIMIT_COLUMNS])

    stats = {"files": n_files, "years": {}}
    for year, parts in sorted(buckets.items()):
        table = pd.concat(parts, ignore_index=True).drop_duplicates(subset=["trade_date", "security_id"])
        table.to_parquet(out_dir / f"year={year}.parquet", index=False)
        stats["years"][year] = {"rows": int(len(table))}
    return stats


def load_limit_table(out_dir: Path, year: int | str) -> pd.DataFrame:
    path = Path(out_dir) / f"year={year}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"缺少涨跌停价表 {path}")
    return pd.read_parquet(path)


def limit_series(
    table: pd.DataFrame | None,
    trade_date: str,
    security_ids,
) -> tuple[pd.Series, pd.Series]:
    """从某年的涨跌停表取某日的 (up_limit, down_limit)，index=security_ids；缺失为 NaN。"""
    ids = pd.Index(list(security_ids))
    if table is None or table.empty:
        nan = pd.Series(float("nan"), index=ids, dtype="float64")
        return nan.copy(), nan.copy()
    sub = table[table["trade_date"].astype(str) == str(trade_date)].set_index("security_id")
    up = sub["up_limit"].reindex(ids).astype(float) if "up_limit" in sub.columns else pd.Series(float("nan"), index=ids)
    down = sub["down_limit"].reindex(ids).astype(float) if "down_limit" in sub.columns else pd.Series(float("nan"), index=ids)
    return up, down