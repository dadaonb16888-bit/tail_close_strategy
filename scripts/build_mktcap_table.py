"""构建市值/流通股本表 → data/metadata/mktcap/year=YYYY.parquet。

数据来源：金玥每日横截面 CSV（含 `流通股本（股）`、`总市值（元）`）。
目前只有 2026 年横截面提供这些字段；历史年份无市值数据。

用法：
    .venv\\Scripts\\python.exe scripts\\build_mktcap_table.py --csv-dir <2026横截面目录>
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tail_close.data.market_cap import (  # noqa: E402
    build_mktcap_table_from_cross_section,
    build_mktcap_table_from_full_zip,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="构建市值/流通股本表")
    ap.add_argument("--csv-dir", default=None, help="金玥横截面 CSV 目录")
    ap.add_argument("--zip", default=None, help="单票全量日线 CSV zip（补 1991–2025 历史市值）")
    ap.add_argument("--out", default=str(ROOT / "data" / "metadata" / "mktcap"))
    args = ap.parse_args()

    rc = 0
    if args.csv_dir:
        d = Path(args.csv_dir)
        if not d.exists():
            print(f"[FAIL] 目录不存在：{d}")
            return 2
        stats = build_mktcap_table_from_cross_section(d, Path(args.out))
        print(f"[OK] 横截面 {stats}")
        rc = 0 if stats.get("files") else 1
    if args.zip:
        z = Path(args.zip)
        if not z.exists():
            print(f"[FAIL] 找不到 {z}")
            return 2
        stats = build_mktcap_table_from_full_zip(z, Path(args.out))
        print(f"[OK] 全量zip {stats}")
        rc = 0 if stats.get("files") else 1
    if not args.csv_dir and not args.zip:
        print("[FAIL] 需要 --csv-dir 或 --zip")
        return 2
    print(f"输出 → {args.out}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
