"""Phase 4：参数敏感性扫描（top_n × 卖出规则）。

用法：
    .venv\\Scripts\\python.exe scripts\\run_sensitivity.py --start 20240101 --end 20241231 --signal S1
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.analysis.stats import newey_west_t  # noqa: E402
from tail_close.backtest.engine import CostModel  # noqa: E402
from tail_close.backtest.metrics import daily_portfolio_returns, performance_stats  # noqa: E402
from tail_close.backtest.pipeline import BacktestConfig, run_backtest  # noqa: E402
from tail_close.providers.offline_jinyue import DEFAULT_ROOT, OfflineDataset  # noqa: E402
from tail_close.signals.definitions import R1, R2, R3, S1, S2, S3  # noqa: E402

SIGNALS = {"S1": S1, "S2": S2, "S3": S3, "R1": R1, "R2": R2, "R3": R3}


def main() -> int:
    ap = argparse.ArgumentParser(description="参数敏感性扫描")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--signal", default="S1", choices=sorted(SIGNALS))
    ap.add_argument("--top-ns", nargs="+", type=int, default=[20, 30, 50, 80, 100])
    ap.add_argument("--exit-rules", nargs="+", default=["next_open", "next_close"], choices=["next_open", "next_close"])
    ap.add_argument("--drop-unknown-st", action=argparse.BooleanOptionalAction, default=True,
                    help="严格剔除未知 ST（默认开启；--no-drop-unknown-st 保留未知做对照）")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "sensitivity"))
    args = ap.parse_args()

    ds = OfflineDataset(root=args.root)
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{args.root}")
        return 2

    rows = []
    for top_n in args.top_ns:
        for exit_rule in args.exit_rules:
            spec = replace(SIGNALS[args.signal], top_n=top_n)
            cfg = BacktestConfig(
                start=args.start, end=args.end, signal=spec, top_n=top_n,
                exit_rule=exit_rule, drop_unknown_st=args.drop_unknown_st, cost=CostModel(),
            )
            res = run_backtest(ds, cfg)
            r = daily_portfolio_returns(res.trades)
            s = performance_stats(r) if len(r) else {}
            row = {"signal": args.signal, "top_n": top_n, "exit_rule": exit_rule,
                   "n_trades": int((res.trades["status"] == "FILLED").sum()) if len(res.trades) else 0}
            for k in ("avg_daily", "sharpe", "max_drawdown", "annualized_return"):
                row[k] = s.get(k)
            row["nw_t"] = newey_west_t(r)["t"] if len(r) else None
            rows.append(row)
            print(f"top_n={top_n:<4} exit={exit_rule:<10} trades={row['n_trades']:<5} "
                  f"avg_daily={row['avg_daily']} sharpe={row['sharpe']}")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows)
    df.to_csv(out / f"sensitivity_{args.signal}_{args.start}_{args.end}.csv", index=False)
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
