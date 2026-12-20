"""Phase 3：S1 / S2 / S3 信号对比回测，输出对比表。

用法：
    .venv\\Scripts\\python.exe scripts\\compare_signals.py --start 20240101 --end 20241231 --top-n 50

注意：每个信号都会完整读一遍日线+分钟数据，三个信号一起跑约 3 倍耗时。
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.analysis.robustness import cost_scenario  # noqa: E402
from tail_close.analysis.stats import bootstrap_ci, newey_west_t  # noqa: E402
from tail_close.backtest.engine import CostModel  # noqa: E402
from tail_close.backtest.metrics import daily_portfolio_returns, performance_stats  # noqa: E402
from tail_close.backtest.pipeline import BacktestConfig, run_backtest  # noqa: E402
from tail_close.providers.offline_jinyue import DEFAULT_ROOT, OfflineDataset  # noqa: E402
from tail_close.signals.definitions import R1, R2, R3, S1, S2, S3  # noqa: E402

SIGNALS = {"S1": S1, "S2": S2, "S3": S3, "R1": R1, "R2": R2, "R3": R3}


def main() -> int:
    ap = argparse.ArgumentParser(description="S1/S2/S3 对比回测")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--signals", nargs="+", default=["S1", "S2", "S3"], choices=sorted(SIGNALS))
    ap.add_argument("--top-n", type=int, default=50)
    ap.add_argument("--exit-rule", default="next_open", choices=["next_open", "next_close"])
    ap.add_argument("--drop-unknown-st", action=argparse.BooleanOptionalAction, default=True,
                    help="严格剔除未知 ST（默认开启；--no-drop-unknown-st 保留未知做对照）")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "compare"))
    args = ap.parse_args()

    ds = OfflineDataset(root=args.root)
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{args.root}")
        return 2

    out = Path(args.out) / f"{args.start}_{args.end}"
    out.mkdir(parents=True, exist_ok=True)
    summary = {}

    for name in args.signals:
        spec = replace(SIGNALS[name], top_n=args.top_n)
        cfg = BacktestConfig(
            start=args.start, end=args.end, signal=spec, top_n=args.top_n,
            exit_rule=args.exit_rule, drop_unknown_st=args.drop_unknown_st, cost=CostModel(),
        )
        res = run_backtest(ds, cfg)
        d = out / name
        d.mkdir(parents=True, exist_ok=True)
        res.trades.to_csv(d / "trades.csv", index=False)
        res.daily.to_csv(d / "daily_summary.csv", index=False)

        r = daily_portfolio_returns(res.trades)
        stats = performance_stats(r) if len(r) else {"n_days": 0}
        if len(r):
            stats["nw_t"] = newey_west_t(r)["t"]
            ci = bootstrap_ci(r, block=5)
            stats["boot_ci_lo"], stats["boot_ci_hi"] = ci["lo"], ci["hi"]
            cost_scenario(res.trades).to_csv(d / "cost_scenario.csv")
        if len(res.trades):
            stats["n_trades"] = int((res.trades["status"] == "FILLED").sum())
            stats["n_skipped_limit_up"] = int((res.trades["status"] == "SKIP_LIMIT_UP").sum())
            stats["n_deferred"] = int((res.trades["status"] == "DEFERRED").sum())
        summary[name] = stats

    df = pd.DataFrame(summary).T
    df.to_csv(out / "comparison.csv")
    (out / "comparison.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(df.round(4).to_string())
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
