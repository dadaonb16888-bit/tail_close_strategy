"""R13/R14：运行清单（manifest）与输出指纹。"""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from tail_close.config import load_config


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def git_sha() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[3],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _output_fingerprints(output_dir: Path) -> dict:
    if not output_dir.exists():
        return {}
    out = {}
    for p in sorted(output_dir.rglob("*")):
        if p.is_file() and p.name != "run_manifest.json":
            out[str(p.relative_to(output_dir))] = {
                "size": p.stat().st_size,
                "sha256": sha256_file(p),
            }
    return out


def build_manifest(
    dataset=None,
    cfg: dict | None = None,
    command: str | None = None,
    output_dir: str | Path | None = None,
    extra: dict | None = None,
) -> dict:
    cfg = cfg if cfg is not None else load_config()
    data_info: dict = {}
    if dataset is not None:
        try:
            data_info["coverage"] = dataset.summarize_coverage()
        except Exception:
            data_info["root"] = str(getattr(dataset, "root", ""))
    meta_dir = Path(cfg.get("data", {}).get("metadata_dir") or Path(__file__).resolve().parents[3] / "data" / "metadata")
    listing = meta_dir / "listing.parquet"
    if listing.exists():
        data_info["listing_sha256"] = sha256_file(listing)
    config_source = cfg.get("_source")
    config_clean = {k: v for k, v in cfg.items() if k != "_source"}
    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "command": command or " ".join(sys.argv),
        "git_sha": git_sha(),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "packages": {"pandas": pd.__version__, "numpy": np.__version__},
        "config_source": config_source,
        "config_file_sha256": sha256_file(Path(config_source)) if config_source and Path(config_source).exists() else None,
        "config_effective": config_clean,
        "data": data_info,
        "outputs": _output_fingerprints(Path(output_dir)) if output_dir else {},
        "extra": extra or {},
        "known_environment_limits": {
            "git_cli": "git_sha 为 null 时表示本机没有可用 git 命令行，需用 GitHub 连接器核对提交",
            "raw_data_hash": "未对 43GB 原始分钟 zip 做全量哈希；记录覆盖年份与交易日数",
            "fee_assumption": "统一费率假设，非历史逐年真实费率；成本敏感性单列",
        },
    }
    return manifest


def write_manifest(out_dir: str | Path, **kwargs) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest(output_dir=out, **kwargs)
    path = out / "run_manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path