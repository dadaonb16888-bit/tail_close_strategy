"""配置读取测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from tail_close.config import data_root, load_config

pytestmark = pytest.mark.synthetic


def test_load_default_example_config():
    cfg = load_config()
    assert "data" in cfg and "scope" in cfg
    assert cfg["scope"]["exclude_bse"] is True
    assert cfg["scope"]["exclude_st"] is True
    assert Path(cfg["_source"]).name in {"data.yaml", "data.yaml.example"}
    assert data_root(cfg).name == "股票"


def test_load_config_missing_file_returns_empty():
    assert load_config(Path(__file__).with_name("no_such.yaml")) == {}