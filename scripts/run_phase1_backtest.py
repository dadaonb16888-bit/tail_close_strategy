"""运行 Phase 1 尾盘信号回测（需要真实离线数据；结果写入 outputs/backtest/）。

用法：
    .venv\\Scripts\\python.exe scripts\\run_phase1_backtest.py --start 20240101 --end 20240630 --signal S1 --top-n 50
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.audit.manifest import write_manifest  # noqa: E402
from tail_close.backtest.pipeline import BacktestConfig, run_backtest  # noqa: E402
from tail_close.config import cost_model_from_config, data_root, load_config, scope_from_config  # noqa: E402
from tail_close.providers.offline_jinyue import OfflineDataset  # noqa: E402
from tail_close.signals.definitions import R1, R2, R3, S1, S2, S3  # noqa: E402

SIGNALS = {"S1": S1, "S2": S2, "S3": S3, "R1": R1, "R2": R2, "R3": R3}


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 1 尾盘信号回测")
    ap.add_argument("--config", default=None, help="配置文件路径（默认 config/data.yaml 或 example）")
    ap.add_argument("--root", default=None)
    ap.add_argument("--start", required=True, help="YYYYMMDD")
    ap.add_argument("--end", required=True, help="YYYYMMDD")
    ap.add_argument("--signal", default="S1", choices=sorted(SIGNALS))
    ap.add_argument("--top-n", type=int, default=50)
    ap.add_argument("--exit-rule", default="next_open", choices=["next_open", "next_close"])
    ap.add_argument("--capital", type=float, default=1_000_000.0)
    ap.add_argument("--drop-unknown-st", action="store_true")
    ap.add_argument("--neutralize", action="store_true", help="打分前做 板块×市值 中性化")
    ap.add_argument("--cash-constrained", action="store_true", help="启用单一现金账户约束")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "backtest"))
    args = ap.parse_args()

    cfg = load_config(args.config)
    root = args.root or str(data_root(cfg))
    scope = scope_from_config(cfg)
    ds = OfflineDataset(root=root, exclude_bse=scope["exclude_bse"])
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{root}。先把离线数据放好或指定 --root。")
        return 2

    spec = replace(SIGNALS[args.signal], top_n=args.top_n)
    cfg_bt = BacktestConfig(
        start=args.start, end=args.end, signal=spec, top_n=args.top_n,
        exit_rule=args.exit_rule, capital=args.capital,
        drop_unknown_st=args.drop_unknown_st or scope["drop_unknown_st"],
        cost=cost_model_from_config(cfg),
        size_neutral=args.neutralize, cash_constrained=args.cash_constrained,
    )
    res = run_backtest(ds, cfg_bt)

    out = Path(args.out) / f"{args.signal}_{args.start}_{args.end}"
    out.mkdir(parents=True, exist_ok=True)
    res.trades.to_csv(out / "trades.csv", index=False)
    res.daily.to_csv(out / "daily_summary.csv", index=False)
    if res.nav is not None and len(res.nav):
        res.nav.to_csv(out / "nav.csv", index=False)

    if len(res.daily):
        filled = res.daily.dropna(subset=["mean_net_return"])
        print(f"交易日 {len(res.daily)}，成交笔数 {int(res.daily['n_filled'].sum())}")
        if len(filled):
            from tail_close.backtest.metrics import daily_portfolio_returns, performance_stats
            from tail_close.analysis.stats import bootstrap_ci, newey_west_t

            r = daily_portfolio_returns(res.trades.drop(columns=["account_return"], errors="ignore"))
            stats = performance_stats(r)
            stats["nw_t"] = newey_west_t(r)["t"]
            stats["boot_ci"] = bootstrap_ci(r, block=5)
            if res.nav is not None and len(res.nav) > 1:
                from tail_close.backtest.metrics import nav_daily_returns
                acct_r = nav_daily_returns(res.nav)
                ast = performance_stats(acct_r)
                stats["account_total_return"] = ast.get("total_return")
                stats["account_annualized_return"] = ast.get("annualized_return")
                stats["account_max_drawdown"] = ast.get("max_drawdown")
                stats["account_avg_daily"] = ast.get("avg_daily")
                stats["account_nw_t"] = newey_west_t(acct_r)["t"] if len(acct_r) > 2 else None
            (out / "metrics.json").write_text(__import__("json").dumps(stats, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(f"逐笔日均净收益 {stats['avg_daily']:.4%} | 夏普 {stats['sharpe']:.2f} | 最大回撤 {stats['max_drawdown']:.2%}")
            if "account_avg_daily" in stats:
                print(f"账户日均收益 {stats['account_avg_daily']:.4%} | 账户累计 {stats['account_total_return']:.2%} | 账户最大回撤 {stats['account_max_drawdown']:.2%}")
    else:
        print("无交易记录。")
    write_manifest(out, dataset=ds, cfg=cfg, extra={"args": vars(args)})
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
