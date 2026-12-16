"""构建尾盘切片：把 1 分钟数据裁成 14:20-15:00（41 根）并按年分区落盘。

用法（在有数据的机器上）：
    .venv\\\\Scripts\\\\python.exe scripts\\\\build_tail_slice.py --start 20150101 --end 20260313
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.data.tail_slice import extract_tail_slice, slice_quality, write_tail_slice  # noqa: E402
from tail_close.providers.offline_jinyue import DEFAULT_ROOT, OfflineDataset  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="构建尾盘切片")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="离线数据根目录")
    ap.add_argument("--start", default=None, help="起始日 YYYYMMDD（含）")
    ap.add_argument("--end", default=None, help="结束日 YYYYMMDD（含）")
    ap.add_argument("--out", default=str(ROOT / "data" / "processed" / "tail_slice"))
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 天（调试用）")
    args = ap.parse_args()

    ds = OfflineDataset(root=args.root)
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{args.root}")
        return 2

    days = sorted(d for y in ds.minute_years() for d in ds.minute_days(y))
    if args.start:
        days = [d for d in days if d >= args.start]
    if args.end:
        days = [d for d in days if d <= args.end]
    if args.limit:
        days = days[: args.limit]
    print(f"待处理 {len(days)} 天 → {args.out}")

    stats = []
    t0 = time.time()
    for i, day in enumerate(days, 1):
        minute = ds.load_minute_day(day, int(day[:4]))
        tail = extract_tail_slice(minute)
        q = slice_quality(minute, tail)
        write_tail_slice(tail, args.out, day)
        stats.append({"trade_date": day, **q})
        if i % 50 == 0 or i == len(days):
            print(f"  [{i}/{len(days)}] {day} 用时 {time.time() - t0:.1f}s")

    out_csv = ROOT / "outputs" / "data_audit" / "tail_slice_quality.csv"
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(stats).to_csv(out_csv, index=False)
    print(f"完成，质量表 → {out_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
