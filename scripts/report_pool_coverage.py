"""P1-06：严格 ST 池覆盖分层披露（逐年 × 交易板块）。

读取 eval panel parquet（长表：trade_date/board/tradable/is_st/st_known），输出每年每板块的
原始行数、已知 ST 剔除、ST 未知剔除、其他排除、最终可选数及明确分母。

用法：
    .venv\\Scripts\\python.exe scripts\\report_pool_coverage.py \
        --panel outputs\\strict_baseline_2024\\...\\panel.parquet \
        --out outputs\\pool_coverage
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.data.universe import strict_pool_coverage_by_year_board  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="严格 ST 池逐年×板块覆盖分层披露")
    ap.add_argument("--panel", required=True, help="eval panel parquet 路径（可多次指定）")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "pool_coverage"))
    args = ap.parse_args()
    paths = [Path(p) for p in args.panel.split(",") if p.strip()]
    frames = []
    for p in paths:
        if not p.exists():
            print(f"[FAIL] 找不到面板：{p}")
            return 2
        frames.append(pd.read_parquet(p, columns=["trade_date", "board", "tradable", "is_st", "st_known"]))
    panel = pd.concat(frames, ignore_index=True)
    table = strict_pool_coverage_by_year_board(panel)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    csv = out / "strict_pool_coverage.csv"
    table.to_csv(csv, index=False)
    print(table.to_string(index=False))
    print(f"[OK] 写出 {csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
