"""R11：字段单位、ST 未知比例与费用假设的元数据审计。

输出 JSON + CSV（仅脱敏汇总，不含原始行情）：
  outputs/metadata_audit/metadata_summary.json
  outputs/metadata_audit/st_unknown_by_year.csv
"""
from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from tail_close.backtest.engine import CostModel  # noqa: E402
from tail_close.config import data_root, load_config, scope_from_config  # noqa: E402
from tail_close.providers.offline_jinyue import OfflineDataset  # noqa: E402


def main() -> int:
    cfg = load_config()
    root = data_root(cfg)
    meta_dir = Path(cfg.get("data", {}).get("metadata_dir") or ROOT / "data" / "metadata")
    out = ROOT / "outputs" / "metadata_audit"
    out.mkdir(parents=True, exist_ok=True)
    ds = OfflineDataset(root=root, exclude_bse=scope_from_config(cfg)["exclude_bse"])
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{root}")
        return 2

    sample_day = "20240102"
    daily = ds.load_daily_day(sample_day)
    implied = daily["close"] / daily["pre_close"] - 1.0
    pct = pd.to_numeric(daily["pct_chg"], errors="coerce")
    err = (implied - pct).abs().dropna()

    rows = []
    for year in (2015, 2020, 2023, 2024):
        path = meta_dir / "st_table" / f"year={year}.parquet"
        if not path.exists():
            continue
        df = pd.read_parquet(path)
        latest_day = df["trade_date"].max()
        latest = df[df["trade_date"] == latest_day]
        scoped = latest[latest["board"].isin(["主板沪", "主板深", "创业板", "科创板"])]
        rows.append({
            "year": year,
            "trade_date": str(latest_day),
            "in_scope_rows": int(len(scoped)),
            "st_true": int(scoped["is_st"].sum()),
            "st_known": int(scoped["st_known"].sum()),
            "unknown_st_share": float((~scoped["st_known"]).mean()) if len(scoped) else np.nan,
        })
    st_df = pd.DataFrame(rows)
    st_df.to_csv(out / "st_unknown_by_year.csv", index=False)

    summary = {
        "field_contract": {
            "trade_date": {"format": "YYYYMMDD 字符串/整数", "source": "provider 标准化"},
            "timestamp": {"convention": "interval_end", "timezone": "Asia/Shanghai", "bars_per_day": 241},
            "close/open/high/low": {"unit": "元（不复权）", "use": "成交价与估值；复权只用于总收益"},
            "volume": {"unit": "股", "use": "成交量/流动性"},
            "amount": {"unit": "元", "use": "成交额/VWAP"},
            "pct_chg": {
                "unit": "小数（0.01=1%）",
                "verified_by": f"{sample_day} close/pre_close-1 与 pct_chg 最大绝对误差",
                "max_abs_error": float(err.max()) if len(err) else None,
                "note": "R11 已移除按绝对值猜单位的逻辑，_pre_close 需显式 pct_unit",
            },
            "adj_factor": {"unit": "复权因子", "use": "买入日/卖出日比值计算含分红拆股总回报"},
            "float_shares": {"unit": "股", "use": "cutoff 可见价格 × 流通股本 = 流通市值"},
        },
        "metadata_sources": {
            "limit_price": {
                "path": "data/metadata/limit_price",
                "fields": ["trade_date", "security_id", "pre_close", "up_limit", "down_limit"],
                "status": "派生/推算表；跌停价可能由对称差分推得，不能宣称为交易所原始精确字段",
                "fallback": "单跑/批量缺表时回退 round(pre_close*(1±rate)) 近似，结果需标注推断",
            },
            "st_table": {
                "path": "data/metadata/st_table",
                "status": "主板由涨跌停幅度推断；创业板/科创板 2025 年前 st_known=false（未知）",
                "policy": "默认严格剔除未知 ST（exclude_unknown_st=true，st_known=False 不可买）；仅显式设置 exclude_unknown_st=false 时保留未知做对照",
            },
            "listing": {"path": "data/metadata/listing.parquet", "status": "上市首日快照推定，跨窗老股用工作日差估算市值"},
            "mktcap": {"path": "data/metadata/mktcap", "status": "流通股本/总市值表；中性化使用 cutoff 价格重算"},
        },
        "fees": {
            "model": asdict(CostModel()),
            "status": "统一假设费率（2010–2026 未逐年切换历史官方费率），报告中必须标为统一情景",
            "sensitivity": "成本 0–3 倍情景只线性缩放已成交单笔；不是容量/重跑现金决策测试",
        },
        "st_unknown": rows,
    }
    (out / "metadata_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(st_df.round(4).to_string(index=False))
    print(f"pct_chg 单位校验最大误差 {summary['field_contract']['pct_chg']['max_abs_error']:.2e}")
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
