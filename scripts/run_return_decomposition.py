"""E01/E06：尾盘隔夜收益分段与 T+1 多退出时点研究。

用法：
    .venv\\Scripts\\python.exe scripts\\run_return_decomposition.py --start 20240101 --end 20241231 --signal S1 --top-n 50
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.analysis.decomposition import (  # noqa: E402
    DEFAULT_EXIT_CLOCKS,
    run_decomposition,
    summarize_decomposition,
)
from tail_close.audit.manifest import write_manifest  # noqa: E402
from tail_close.config import data_root, load_config, scope_from_config  # noqa: E402
from tail_close.providers.offline_jinyue import OfflineDataset  # noqa: E402
from tail_close.signals.definitions import R1, R2, R3, S1, S2, S3  # noqa: E402

SIGNALS = {"S1": S1, "S2": S2, "S3": S3, "R1": R1, "R2": R2, "R3": R3}


def main() -> int:
    ap = argparse.ArgumentParser(description="E01/E06 收益分段与退出时点")
    ap.add_argument("--config", default=None)
    ap.add_argument("--root", default=None)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--signal", default="S1", choices=sorted(SIGNALS))
    ap.add_argument("--top-n", type=int, default=50)
    ap.add_argument("--out", default=str(ROOT / "outputs" / "decomposition"))
    args = ap.parse_args()

    cfg = load_config(args.config)
    root = args.root or str(data_root(cfg))
    scope = scope_from_config(cfg)
    ds = OfflineDataset(root=root, exclude_bse=scope["exclude_bse"])
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{root}")
        return 2
    raw = run_decomposition(
        ds, args.start, args.end, SIGNALS[args.signal], top_n=args.top_n,
        exclude_st=scope["exclude_st"], drop_unknown_st=scope["drop_unknown_st"],
    )
    out = Path(args.out) / f"{args.signal}_{args.start}_{args.end}"
    out.mkdir(parents=True, exist_ok=True)
    if raw.empty:
        print("[FAIL] 无候选记录")
        return 1
    daily, summary = summarize_decomposition(raw, exit_clocks=DEFAULT_EXIT_CLOCKS)
    raw.to_csv(out / "decomposition_raw.csv", index=False)
    daily.to_csv(out / "decomposition_daily.csv")
    summary.to_csv(out / "decomposition_summary.csv", index=False)
    meta = {
        "signal": args.signal,
        "start": args.start,
        "end": args.end,
        "top_n": args.top_n,
        "exit_clocks": list(DEFAULT_EXIT_CLOCKS),
        "n_candidates": summary.attrs.get("n_candidates"),
        "n_entry_ok": summary.attrs.get("n_entry_ok"),
        "max_compound_error": summary.attrs.get("max_compound_error"),
        "reject_counts": raw["reject_reason"].fillna("").value_counts().to_dict(),
    }
    (out / "decomposition_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    write_manifest(out, dataset=ds, cfg=cfg, extra={"args": vars(args)})
    print(summary.round(4).to_string(index=False))
    print(f"\n候选 {meta['n_candidates']}，入场有效 {meta['n_entry_ok']}，复合对账最大误差 {meta['max_compound_error']:.2e}")
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())