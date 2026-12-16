"""数据到位检查：一键回答「这台机器现在有没有可用的离线数据」。

用法：
    .venv\\\\Scripts\\\\python.exe scripts\\\\check_data.py [--root D:\\\\BaiduNetdiskDownload\\\\股票]
退出码：0 = 数据可用；1 = 数据不可用（会列出缺什么）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tail_close.config import data_root, load_config  # noqa: E402
from tail_close.providers.offline_jinyue import OfflineDataset  # noqa: E402


def main() -> int:
    cfg = load_config()
    ap = argparse.ArgumentParser(description="检查离线数据是否就位")
    ap.add_argument("--root", default=str(data_root(cfg)))
    args = ap.parse_args()

    print(f"配置文件：{cfg.get('_source', '(未找到)')}")
    root = Path(args.root)
    print(f"数据根目录：{root}  存在={root.exists()}")

    ds = OfflineDataset(root=root)
    problems: list[str] = []

    if not ds.minute_dir.exists():
        problems.append(f"缺分钟目录：{ds.minute_dir}")
    else:
        zips = sorted(ds.minute_dir.glob("*.zip"))
        total_gb = sum(p.stat().st_size for p in zips) / 1024**3
        print(f"分钟 zip：{len(zips)} 个，共 {total_gb:.1f} GB（{zips[0].stem if zips else '-'} ~ {zips[-1].stem if zips else '-'}）")
        if not zips:
            problems.append("分钟目录里没有 *.zip")

    if not ds.daily_zip.exists():
        problems.append(f"缺日线 zip：{ds.daily_zip}")
    else:
        print(f"日线 zip：{ds.daily_zip.stat().st_size / 1024**3:.2f} GB")

    if not problems:
        cov = ds.summarize_coverage()
        print(f"分钟覆盖年份：{cov['minute_years']}")
        print(f"分钟交易日数：{cov['minute_days_total']}；日线交易日数：{cov['daily_days_total']}")

    if problems:
        print("\n[FAIL] 数据不可用：")
        for p in problems:
            print("  -", p)
        return 1

    print("\n[OK] 离线数据可用，可以运行 live 测试与回测。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
