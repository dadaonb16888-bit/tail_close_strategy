"""Phase 2：因子检验（IC / 分层 / 相关性），需要真实离线数据。

用法：
    .venv\\Scripts\\python.exe scripts\\run_factor_validation.py --start 20240101 --end 20241231 --cutoff 14:30
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.analysis.panel import build_eval_panel, evaluate_panel  # noqa: E402
from tail_close.providers.offline_jinyue import DEFAULT_ROOT, OfflineDataset  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 2 因子检验")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--cutoff", default="14:30", help="信号截止时点 HH:MM")
    ap.add_argument("--n-quantiles", type=int, default=5)
    ap.add_argument("--drop-unknown-st", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "validation"))
    args = ap.parse_args()

    ds = OfflineDataset(root=args.root)
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{args.root}")
        return 2

    panel = build_eval_panel(
        ds, args.start, args.end, cutoff=args.cutoff, drop_unknown_st=args.drop_unknown_st,
    )
    out = Path(args.out) / f"cutoff_{args.cutoff.replace(':', '')}_{args.start}_{args.end}"
    out.mkdir(parents=True, exist_ok=True)
    if panel.empty:
        print("[FAIL] 面板为空（检查日期范围与数据路径）")
        return 1

    panel.to_parquet(out / "panel.parquet", index=False)
    ev = evaluate_panel(panel, n_quantiles=args.n_quantiles)
    ev["ic"].to_csv(out / "ic_daily.csv")
    ev["ic_summary"].to_csv(out / "ic_summary.csv")
    ev["quantile"].to_csv(out / "quantile_returns.csv")
    ev["factor_corr"].to_csv(out / "factor_corr.csv")

    print(f"面板行数 {len(panel)}，交易日 {panel['trade_date'].nunique()}")
    print(ev["ic_summary"].round(4).to_string())
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
