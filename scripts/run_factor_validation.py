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
from tail_close.audit.manifest import write_manifest  # noqa: E402
from tail_close.config import data_root, load_config, scope_from_config  # noqa: E402
from tail_close.providers.offline_jinyue import OfflineDataset  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 2 因子检验")
    ap.add_argument("--config", default=None)
    ap.add_argument("--root", default=None)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--cutoff", default="14:30", help="信号截止时点 HH:MM")
    ap.add_argument("--n-quantiles", type=int, default=5)
    ap.add_argument("--drop-unknown-st", action="store_true")
    ap.add_argument("--factor-family", choices=["legacy", "asof", "both"], default="legacy",
                    help="legacy=原 9 因子；asof=R10 全天累计/固定窗口；both=两族并列")
    ap.add_argument("--include-segments", action="store_true",
                    help="追加入场→收盘、收盘→次日开盘收益，用于 E01 分解")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "validation"))
    ap.add_argument("--from-panel", default=None, help="跳过面板构建，直接评估已保存的 panel.parquet")
    args = ap.parse_args()

    cfg = load_config(args.config)
    root = args.root or str(data_root(cfg))
    scope = scope_from_config(cfg)
    ds = OfflineDataset(root=root, exclude_bse=scope["exclude_bse"])
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{root}")
        return 2

    suffix = "" if args.factor_family == "legacy" else f"_{args.factor_family}"
    out = Path(args.out) / f"cutoff_{args.cutoff.replace(':', '')}_{args.start}_{args.end}{suffix}"
    out.mkdir(parents=True, exist_ok=True)
    if args.from_panel:
        panel = pd.read_parquet(args.from_panel)
    else:
        panel = build_eval_panel(
            ds, args.start, args.end, cutoff=args.cutoff,
            drop_unknown_st=args.drop_unknown_st or scope["drop_unknown_st"],
            exclude_st=scope["exclude_st"],
            factor_family=args.factor_family, include_segments=args.include_segments,
            chunk_dir=out / "_panel_chunks",
        )
    if panel.empty:
        print("[FAIL] 面板为空（检查日期范围与数据路径）")
        return 1

    if not args.from_panel:
        panel.to_parquet(out / "panel.parquet", index=False)
    ev = evaluate_panel(panel, n_quantiles=args.n_quantiles)
    ev["ic"].to_csv(out / "ic_daily.csv")
    ev["ic_summary"].to_csv(out / "ic_summary.csv")
    if len(ev.get("ic_pearson", [])):
        ev["ic_pearson"].to_csv(out / "ic_pearson_daily.csv")
        ev["ic_summary_pearson"].to_csv(out / "ic_summary_pearson.csv")
        ev["factor_corr_daily_mean"].to_csv(out / "factor_corr_daily_mean.csv")
    ev["quantile"].to_csv(out / "quantile_returns.csv")
    ev["factor_corr"].to_csv(out / "factor_corr.csv")
    write_manifest(out, dataset=ds, cfg=cfg, extra={"args": vars(args)})

    print(f"面板行数 {len(panel)}，交易日 {panel['trade_date'].nunique()}")
    print(ev["ic_summary"].round(4).to_string())
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
