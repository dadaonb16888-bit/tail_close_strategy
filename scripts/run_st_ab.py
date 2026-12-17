"""Phase 1 验收：创业板/科创板「未知 ST」双池 A/B 对比。

同一时间区间、同一信号，分别按
  A: 保留未知 ST（默认，st_known=False 的创业板/科创板股票仍在池内）
  B: 剔除未知 ST（drop_unknown_st=True）
各跑一遍回测，输出对比表。

用法：
    .venv\\Scripts\\python.exe scripts\\run_st_ab.py --start 20240101 --end 20241231 --signal S1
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
    ap = argparse.ArgumentParser(description="未知 ST 双池 A/B")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--signal", default="S1", choices=sorted(SIGNALS))
    ap.add_argument("--top-n", type=int, default=50)
    ap.add_argument("--out", default=str(ROOT / "outputs" / "st_ab"))
    args = ap.parse_args()

    ds = OfflineDataset(root=args.root)
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{args.root}")
        return 2

    out = Path(args.out) / f"{args.signal}_{args.start}_{args.end}"
    out.mkdir(parents=True, exist_ok=True)
    rows = {}
    for label, drop in (("keep_unknown_st", False), ("drop_unknown_st", True)):
        spec = replace(SIGNALS[args.signal], top_n=args.top_n)
        cfg = BacktestConfig(start=args.start, end=args.end, signal=spec, top_n=args.top_n,
                             drop_unknown_st=drop, cost=CostModel())
        res = run_backtest(ds, cfg)
        d = out / label
        d.mkdir(parents=True, exist_ok=True)
        res.trades.to_csv(d / "trades.csv", index=False)
        r = daily_portfolio_returns(res.trades)
        s = performance_stats(r) if len(r) else {"n_days": 0}
        if len(r):
            s["nw_t"] = newey_west_t(r)["t"]
        s["n_trades"] = int((res.trades["status"] == "FILLED").sum()) if len(res.trades) else 0
        rows[label] = s
        print(label, {k: (round(v, 6) if isinstance(v, float) else v) for k, v in s.items()})

    df = pd.DataFrame(rows).T
    df.to_csv(out / "ab_summary.csv")
    if "keep_unknown_st" in rows and "drop_unknown_st" in rows:
        d_avg = rows["keep_unknown_st"].get("avg_daily", float("nan")) - rows["drop_unknown_st"].get("avg_daily", float("nan"))
        print(f"日均净收益差（保留 − 剔除）: {d_avg:.6%}")
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
