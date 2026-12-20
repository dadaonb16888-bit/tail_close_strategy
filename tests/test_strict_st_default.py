"""默认口径：不买 ST，严格剔除无法确认非 ST（st_known=False）的股票。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from tail_close.config import load_config, scope_from_config  # noqa: E402
import run_batch_suite  # noqa: E402


def test_scope_defaults_to_strict_unknown_st():
    assert scope_from_config({})["drop_unknown_st"] is True
    assert scope_from_config({"scope": {"exclude_unknown_st": False}})["drop_unknown_st"] is False
    cfg = load_config(ROOT / "config" / "data.yaml.example")
    assert scope_from_config(cfg)["drop_unknown_st"] is True
    assert scope_from_config(cfg)["exclude_bse"] is True and scope_from_config(cfg)["exclude_st"] is True


def test_batch_suite_default_scenarios_are_strict_with_explicit_keep_control():
    sc = {s.name: s for s in run_batch_suite.build_scenarios()}
    assert sc["cmp_S1_top50_open"].drop_unknown_st is True
    assert sc["sens_S1_top50_next_open"].drop_unknown_st is True
    assert sc["neutral_S1_top50_open"].drop_unknown_st is True
    assert sc["cash_S1_top50_open"].drop_unknown_st is True
    assert sc["st_ab_drop_unknown"].drop_unknown_st is True
    assert sc["st_ab_keep_unknown"].drop_unknown_st is False
    only = run_batch_suite.build_scenarios(only_compare=True, signal_set="reversal")
    assert all(s.drop_unknown_st is True for s in only)
