"""配置读取：config/data.yaml（优先）或 config/data.yaml.example（默认示例）。

配置里绝不应出现任何账号、密码、Token。
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_CONFIG_PATHS = (
    ROOT / "config" / "data.yaml",
    ROOT / "config" / "data.yaml.example",
)


def load_config(path: str | Path | None = None) -> dict:
    """读配置；无 yaml 时返回空 dict。返回的 dict 带 `_source` 字段标明来源。"""
    candidates = [Path(path)] if path else list(DEFAULT_CONFIG_PATHS)
    for p in candidates:
        if p.exists():
            with open(p, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            cfg["_source"] = str(p)
            return cfg
    return {}


def data_root(cfg: dict | None = None) -> Path:
    """配置里的 data.root；缺省回退到 D:/BaiduNetdiskDownload/股票。"""
    cfg = cfg if cfg is not None else load_config()
    raw = (cfg.get("data") or {}).get("root") or r"D:\BaiduNetdiskDownload\股票"
    return Path(raw)


def metadata_dir(cfg: dict | None = None) -> Path:
    """配置里的 data.metadata_dir；缺省为项目 data/metadata。"""
    cfg = cfg if cfg is not None else load_config()
    raw = (cfg.get("data") or {}).get("metadata_dir")
    return Path(raw) if raw else ROOT / "data" / "metadata"


def cost_model_from_config(cfg: dict | None = None):
    """从 config.backtest 构造 CostModel；缺省沿用项目统一费率假设。"""
    from tail_close.backtest.engine import CostModel

    cfg = cfg if cfg is not None else load_config()
    bt = cfg.get("backtest") or {}
    return CostModel(
        commission_rate=float(bt.get("commission_rate", 0.00025)),
        min_commission=float(bt.get("min_commission", 5.0)),
        stamp_duty_rate=float(bt.get("stamp_duty_rate", 0.0005)),
        transfer_fee_rate=float(bt.get("transfer_fee_rate", 0.00001)),
        slippage_rate=float(bt.get("slippage_rate", 0.0005)),
    )


def scope_from_config(cfg: dict | None = None) -> dict:
    """回测/面板统一作用域：剔北交所、不买 ST、未知 ST 是否剔除。"""
    cfg = cfg if cfg is not None else load_config()
    sc = cfg.get("scope") or {}
    return {
        "exclude_bse": bool(sc.get("exclude_bse", True)),
        "exclude_st": bool(sc.get("exclude_st", True)),
        "drop_unknown_st": bool(sc.get("exclude_unknown_st", False)),
        "research_window_end": str(sc.get("research_window_end", "2026-03-13")).replace("-", ""),
    }