"""R11/R14 契约测试：字段单位显式化、统一配置与运行清单指纹。"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from tail_close.audit.manifest import build_manifest, sha256_file, write_manifest
from tail_close.backtest.pipeline import _pre_close
from tail_close.config import cost_model_from_config, scope_from_config

pytestmark = pytest.mark.synthetic


def test_pre_close_unit_is_explicit_not_guessed():
    daily = pd.DataFrame({"close": [10.05], "pct_chg": [0.5]}, index=["000001.SZ"])
    # 本机数据契约：pct_chg 为小数（0.5 表示 +50%）
    assert _pre_close(daily, "000001.SZ") == pytest.approx(10.05 / 1.5)
    # 若上游明确声明是百分数单位，0.5 表示 +0.5%，前收应为 10.00，而不是旧逻辑的 6.7
    assert _pre_close(daily, "000001.SZ", pct_unit="percent") == pytest.approx(10.0)
    with pytest.raises(ValueError):
        _pre_close(daily, "000001.SZ", pct_unit="ratio")


def test_config_drives_cost_and_scope():
    cfg = {"scope": {"exclude_bse": True, "exclude_st": True, "exclude_unknown_st": True},
           "backtest": {"commission_rate": 0.0003, "slippage_rate": 0.001}}
    c = cost_model_from_config(cfg)
    assert c.commission_rate == pytest.approx(0.0003)
    assert c.slippage_rate == pytest.approx(0.001)
    assert c.stamp_duty_rate == pytest.approx(0.0005)
    sc = scope_from_config(cfg)
    assert sc["drop_unknown_st"] is True and sc["exclude_bse"] is True


def test_manifest_records_config_and_output_hashes(tmp_path):
    out = tmp_path / "run"
    out.mkdir()
    res = out / "summary.csv"
    res.write_text("a,b\n1,2\n", encoding="utf-8")
    path = write_manifest(out, cfg={"data": {"root": "X:/fake"}, "_source": None}, extra={"note": "unit"})
    m = json.loads(path.read_text(encoding="utf-8"))
    assert m["extra"]["note"] == "unit"
    assert m["outputs"]["summary.csv"]["sha256"] == sha256_file(res)
    assert m["config_effective"] == {"data": {"root": "X:/fake"}}
    assert "packages" in m and "known_environment_limits" in m
    # 清单自身不纳入指纹，重复构建输出集合一致
    m2 = build_manifest(cfg={"data": {"root": "X:/fake"}}, output_dir=out)
    assert set(m2["outputs"]) == {"summary.csv"}