"""把 outputs 里的结果拼成 Markdown 验收报告草稿。

用法：
    .venv\\Scripts\\python.exe scripts\\make_report.py --validation outputs\\validation\\cutoff_1430_20240101_20241231 ^
        --compare outputs\\compare\\20240101_20241231 --sensitivity outputs\\sensitivity\\sensitivity_S1_20240101_20241231.csv
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tail_close.analysis.report import build_report  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="生成验收报告草稿")
    ap.add_argument("--validation", default=None)
    ap.add_argument("--compare", default=None)
    ap.add_argument("--sensitivity", default=None)
    ap.add_argument("--out", default=str(ROOT / "outputs" / "REPORT.md"))
    args = ap.parse_args()

    md = build_report(
        validation_dir=Path(args.validation) if args.validation else None,
        compare_dir=Path(args.compare) if args.compare else None,
        sensitivity_file=Path(args.sensitivity) if args.sensitivity else None,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    print(f"报告 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
