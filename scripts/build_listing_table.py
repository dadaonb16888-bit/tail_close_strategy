"""构建上市/退市日期表 → data/metadata/listing.parquet。

来源：逐日扫描日线 zip 中出现的股票，记录每只股票的首个/最后出现日期与出现天数。
用法：
    .venv\\\\Scripts\\\\python.exe scripts\\\\build_listing_table.py [--root D:\\\\BaiduNetdiskDownload\\\\股票]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tail_close.data.listing import build_listing_table, save_listing_table  # noqa: E402
from tail_close.providers.offline_jinyue import DEFAULT_ROOT, OfflineDataset  # noqa: E402


def _daily_ids(ds: OfflineDataset, day: str):
    df = ds.load_daily_day(day)
    if "security_id" in df.columns:
        return df["security_id"]
    for c in ("ts_code", "code", "symbol"):
        if c in df.columns:
            return df[c]
    raise KeyError(f"日线缺少证券代码列：{list(df.columns)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="构建上市/退市日期表")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--out", default=str(ROOT / "data" / "metadata"))
    ap.add_argument("--limit", type=int, default=0, help="只扫前 N 天（调试用）")
    args = ap.parse_args()

    ds = OfflineDataset(root=args.root)
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{args.root}")
        return 2

    days = ds.daily_days()
    if args.limit:
        days = days[: args.limit]
    t0 = time.time()
    gen = ((d, _daily_ids(ds, d)) for d in days)
    table = build_listing_table(gen)
    path = save_listing_table(table, Path(args.out))
    print(f"[OK] {len(table)} 只股票，{len(days)} 个交易日，用时 {time.time() - t0:.1f}s → {path}")
    print(table.head().to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
