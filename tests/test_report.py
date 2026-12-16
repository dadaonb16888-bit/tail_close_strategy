"""报告渲染测试（合成 CSV，仅验证搬运与格式）。"""
from __future__ import annotations

import pandas as pd
import pytest

from tail_close.analysis.report import build_report, md_table

pytestmark = pytest.mark.synthetic


def test_md_table_rounds_and_formats():
    df = pd.DataFrame({"a": [1.23456], "b": ["x"]})
    s = md_table(df, digits=2)
    assert "| a | b |" in s and "| 1.23 | x |" in s
    assert md_table(pd.DataFrame()) == "_（空表）_\n"


def test_build_report_reads_outputs(tmp_path):
    v = tmp_path / "validation"
    v.mkdir()
    pd.DataFrame({"ic_mean": [0.03]}, index=["ret_5"]).to_csv(v / "ic_summary.csv")
    pd.DataFrame({"ret_5": [0.001, 0.002]}, index=[1, 2]).to_csv(v / "quantile_returns.csv")
    pd.DataFrame({"ret_5": [1.0]}).to_csv(v / "factor_corr.csv")
    c = tmp_path / "compare"
    c.mkdir()
    pd.DataFrame({"S1": {"avg_daily": 0.0005}}).to_csv(c / "comparison.csv")
    s = tmp_path / "sens.csv"
    pd.DataFrame({"top_n": [50], "avg_daily": [0.0005]}).to_csv(s, index=False)

    md = build_report(validation_dir=v, compare_dir=c, sensitivity_file=s)
    assert "IC 汇总" in md and "0.03" in md
    assert "信号对比" in md and "0.0005" in md
    assert "参数敏感性" in md
    assert "_未找到" not in md


def test_build_report_marks_missing(tmp_path):
    md = build_report(validation_dir=tmp_path / "nope")
    assert "_未找到 ic_summary.csv_" in md
    assert "_未提供 compare 目录_" in md