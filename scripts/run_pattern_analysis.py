"""E02/E03：读取真实 as-of 因子面板，输出 VWAP 形态与量价四象限的日度/汇总检验。

用法：
    .venv\\Scripts\\python.exe scripts\\run_pattern_analysis.py --panel outputs\\validation\\cutoff_1430_20240101_20241231_asof\\panel.parquet --out outputs\\e02_e03_patterns
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.analysis.patterns import (  # noqa: E402
    pattern_summary,
    volume_price_summary,
)
from tail_close.audit.manifest import write_manifest  # noqa: E402
from tail_close.config import load_config  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="E02/E03 形态与量价交叉检验")
    ap.add_argument("--panel", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--out", default=str(ROOT / "outputs" / "e02_e03_patterns"))
    args = ap.parse_args()

    panel = pd.read_parquet(args.panel)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    p_daily, p_sum = pattern_summary(panel)
    p_daily.to_csv(out / "pattern_daily.csv", index=False)
    p_sum.to_csv(out / "pattern_summary.csv", index=False)

    v_daily, v_sum = volume_price_summary(panel)
    v_daily.to_csv(out / "volume_price_daily.csv", index=False)
    v_sum.to_csv(out / "volume_price_summary.csv", index=False)

    info = {
        "panel_rows": int(len(panel)),
        "n_days": int(panel["trade_date"].nunique()) if "trade_date" in panel.columns else 0,
        "pattern_rules": "pre-registered in factors.asof_factors.classify_vwap_patterns",
        "volume_price_rule": "daily cross-sectional median of amount_accel_5_20 × sign(ret_20_fixed)",
    }
    write_manifest(out, cfg=load_config(args.config), extra={"args": vars(args), "panel_info": info})
    print("== E02 VWAP 形态汇总（超额=相对同日同池均值；毛收益）==")
    print(p_sum.round(5).to_string(index=False) if len(p_sum) else "（无样本）")
    print("\n== E03 放量/缩量 × 价格方向（毛收益）==")
    print(v_sum.round(5).to_string(index=False) if len(v_sum) else "（无样本）")
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
