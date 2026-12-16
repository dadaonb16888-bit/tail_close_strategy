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