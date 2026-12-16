"""验收报告渲染：把 outputs 里的 CSV 拼成一份 Markdown 报告。

只做搬运与格式化，不做任何解释性推断；缺哪个文件就明确写「未找到」。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd


def md_table(df: pd.DataFrame, digits: int = 4) -> str:
    if df is None or df.empty:
        return "_（空表）_\n"
    d = df.copy()
    for c in d.columns:
        if pd.api.types.is_float_dtype(d[c]):
            d[c] = d[c].round(digits)
    head = "| " + " | ".join(str(c) for c in d.columns) + " |"
    sep = "| " + " | ".join("---" for _ in d.columns) + " |"
    rows = ["| " + " | ".join(str(v) for v in row) + " |" for row in d.itertuples(index=False)]
    return "\n".join([head, sep, *rows]) + "\n"


def _read_csv(path: Path) -> pd.DataFrame | None:
    return pd.read_csv(path) if path.exists() else None


def build_report(
    validation_dir: Path | None = None,
    compare_dir: Path | None = None,
    sensitivity_file: Path | None = None,
) -> str:
    parts = ["# 尾盘策略自动验收报告（草稿）\n\n> 由 `scripts/make_report.py` 自动生成；数字来自真实数据运行输出。\n"]

    parts.append("\n## 1. 因子检验（IC / 分层）\n")
    if validation_dir:
        vd = Path(validation_dir)
        ic = _read_csv(vd / "ic_summary.csv")
        q = _read_csv(vd / "quantile_returns.csv")
        corr = _read_csv(vd / "factor_corr.csv")
        parts.append("\n### 1.1 IC 汇总\n" + (md_table(ic) if ic is not None else "_未找到 ic_summary.csv_\n"))
        parts.append("\n### 1.2 分层收益（Q1→Q5）\n" + (md_table(q) if q is not None else "_未找到 quantile_returns.csv_\n"))
        parts.append("\n### 1.3 因子相关矩阵\n" + (md_table(corr) if corr is not None else "_未找到 factor_corr.csv_\n"))
    else:
        parts.append("_未提供 validation 目录_\n")

    parts.append("\n## 2. 信号对比（S1 / S2 / S3）\n")
    if compare_dir:
        cd = Path(compare_dir)
        cmp_ = _read_csv(cd / "comparison.csv")
        parts.append(md_table(cmp_) if cmp_ is not None else "_未找到 comparison.csv_\n")
    else:
        parts.append("_未提供 compare 目录_\n")

    parts.append("\n## 3. 参数敏感性\n")
    if sensitivity_file:
        s = _read_csv(Path(sensitivity_file))
        parts.append(md_table(s) if s is not None else "_未找到敏感性文件_\n")
    else:
        parts.append("_未提供敏感性文件_\n")

    parts.append(
        "\n## 4. 说明\n"
        "- 本报告仅为数据搬运，**不构成策略有效性的结论**；判读需对照 `docs/PHASE2_FACTOR_VALIDATION.md` 的验收判据。\n"
        "- 所有测试结果来自真实离线数据；合成数据测试只验证代码逻辑。\n"
    )
    return "".join(parts)