"""E04：等权市场广度状态分层（真实 as-of 面板）。

用法：
    .venv\\\\Scripts\\\\python.exe scripts\\\\run_breadth_analysis.py --panel outputs\\\\validation_strict_2024\\\\cutoff_1430_20240101_20241231_asof\\\\panel.parquet --out outputs\\\\e04_breadth_strict_2024

范围说明：等权可交易池是市场环境代理，不是沪深300/中证1000官方指数；
历史行业映射缺失，指数/行业子项仍 BLOCKED。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.analysis.market_breadth import (  # noqa: E402
    BREADTH_STATE_INDICATORS,
    breadth_state_summary,
    daily_market_table,
)
from tail_close.audit.manifest import write_manifest  # noqa: E402
from tail_close.config import load_config  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="E04 等权市场广度状态分层")
    ap.add_argument("--panel", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--out", default=str(ROOT / "outputs" / "e04_breadth"))
    ap.add_argument("--n-states", type=int, default=3)
    args = ap.parse_args()

    panel = pd.read_parquet(args.panel)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    market = daily_market_table(panel)
    market.to_csv(out / "market_breadth_daily.csv", index=False)

    daily, summary = breadth_state_summary(panel, n_states=args.n_states)
    daily.to_csv(out / "breadth_state_daily.csv", index=False)
    summary.to_csv(out / "breadth_state_summary.csv", index=False)

    info = {
        "panel_rows": int(len(panel)),
        "n_days": int(panel["trade_date"].nunique()) if "trade_date" in panel.columns else 0,
        "indicators": list(BREADTH_STATE_INDICATORS),
        "state_rule": f"in-sample cross-day {args.n_states}-quantile ranks of breadth indicator; descriptive only",
        "limitations": [
            "equal-weight tradable pool proxy, not official CSI 300/CSI 1000 index",
            "historical industry mapping unavailable; industry relative strength BLOCKED",
        ],
    }
    write_manifest(out, cfg=load_config(args.config), extra={"args": vars(args), "panel_info": info})
    print("== E04 等权市场广度状态分层（毛收益；超额=相对全样本日均池收益）==")
    print(summary.round(5).to_string(index=False) if len(summary) else "（无样本）")
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
