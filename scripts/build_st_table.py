"""构建按年分区的 ST 表 → data/metadata/st_table/year=YYYY.parquet。

两种来源（见 docs/DATA_AUDIT.md §7.5）：
1. 历史（1991–2025）：单票全量 CSV 里的 前收盘价/当日涨停价 → 涨停幅度法（主板 5%=ST）；
2. 2026：金玥每日横截面 CSV 的 `是否ST` 字段（全板块可用）。

用法：
    .venv\\\\Scripts\\\\python.exe scripts\\\\build_st_table.py --zip <股票全量数据.zip> --cross-section-dir <2026横截面目录>
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tail_close.data.universe import build_st_table, build_st_table_from_cross_section  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="构建 ST 表")
    ap.add_argument("--zip", default=str(ROOT / "data" / "raw" / "股票全量数据.zip"), help="单票全量 CSV 的 zip")
    ap.add_argument("--cross-section-dir", default=None, help="2026 金玥横截面 CSV 目录")
    ap.add_argument("--out", default=str(ROOT / "data" / "metadata" / "st_table"))
    args = ap.parse_args()

    out = Path(args.out)
    z = Path(args.zip)
    if z.exists():
        stats = build_st_table(z, out)
        print(f"[OK] 涨停幅度法：{stats['files']} 个 CSV，{len(stats['years'])} 年")
        for y, v in stats["years"].items():
            print(f"  {y}: rows={v['rows']} st={v['st_rows']} known={v['known_rows']}")
    else:
        print(f"[SKIP] 找不到 {z}")

    if args.cross_section_dir:
        stats = build_st_table_from_cross_section(Path(args.cross_section_dir), out)
        print(f"[OK] 横截面：{stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
