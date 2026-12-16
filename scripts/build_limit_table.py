"""构建涨跌停价表 → data/metadata/limit_price/year=YYYY.parquet。

数据来源：单票全量 CSV zip（含 `前收盘价`、`当日涨停价`）。
用法：
    .venv\\\\Scripts\\\\python.exe scripts\\\\build_limit_table.py --zip <股票全量数据.zip>
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tail_close.data.limits import build_limit_table  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="构建涨跌停价表")
    ap.add_argument("--zip", default=str(ROOT / "data" / "raw" / "股票全量数据.zip"))
    ap.add_argument("--out", default=str(ROOT / "data" / "metadata" / "limit_price"))
    args = ap.parse_args()

    z = Path(args.zip)
    if not z.exists():
        print(f"[FAIL] 找不到 {z}")
        return 2
    stats = build_limit_table(z, Path(args.out))
    print(f"[OK] {stats['files']} 个 CSV，{len(stats['years'])} 年")
    for y, v in stats["years"].items():
        print(f"  {y}: rows={v['rows']}")
    print(f"输出 → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
