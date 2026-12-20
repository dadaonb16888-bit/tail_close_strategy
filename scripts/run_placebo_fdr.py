"""Phase 4：安慰剂检验（随机选股）+ 因子 IC 多重检验 FDR 校正。

读取已生成的六年因子检验面板（outputs/validation/cutoff_1430_*），
对 S1（正向尾盘动量）与 R1（反转信号）各做 200 次随机选股安慰剂，
并对 9 个因子 × 6 年的 IC 检验做 Benjamini-Hochberg FDR 校正。

用法：
    .venv\\Scripts\\python.exe scripts\\run_placebo_fdr.py
"""
from __future__ import annotations

import argparse
import glob
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from tail_close.analysis.placebo import actual_daily_returns, placebo_draws  # noqa: E402
from tail_close.analysis.stats import benjamini_hochberg, empirical_p, p_from_t  # noqa: E402
from tail_close.signals.definitions import ALL_SIGNALS, ALL_REGISTERED_SIGNALS, composite_score  # noqa: E402


def _year_from_path(path: Path) -> str:
    m = re.search(r"cutoff_1430_(\d{4})", str(path))
    return m.group(1) if m else str(path)


def _selected_map(panel: pd.DataFrame, spec, top_n: int) -> dict[str, list[str]]:
    # 先按当时可知的 tradable 与因子选股，不依赖未来收益标签；
    # 后续计算实际收益时才使用 fwd_ret，缺失标签不会触发补选别的股票。
    trad = panel[panel["tradable"].astype(bool)]
    factor_cols = list(spec.weights)
    out: dict[str, list[str]] = {}
    for day, g in trad.groupby("trade_date", sort=True):
        fac = g.set_index("security_id")[factor_cols].astype(float)
        score = composite_score(fac, spec)
        ids = score.dropna().nlargest(top_n).index.astype(str).tolist()
        out[str(day)] = ids
    return out


def run_placebo(panel: pd.DataFrame, spec, top_n: int, n_draws: int, seed: int) -> dict:
    sel = _selected_map(panel, spec, top_n)
    actual = actual_daily_returns(panel, sel)
    if actual.empty:
        return {"actual_mean": float("nan"), "null_mean": float("nan"), "p_better": float("nan"), "n_days": 0}
    draws = placebo_draws(panel, top_n, n_draws=n_draws, seed=seed, tradable_col="tradable")
    draws = draws[~np.isnan(draws)]
    actual_mean = float(actual.mean())
    null_mean = float(np.nanmean(draws))
    # 方向性经验 p 值均带有限抽样 +1 修正：
    # p_better = P(null >= actual)：小 → 真实显著优于随机；
    # p_worse  = P(null <= actual)：小 → 真实显著差于随机。
    p_better = empirical_p(actual_mean, draws)
    n = len(draws)
    p_worse = float((1 + (draws <= actual_mean).sum()) / (1 + n)) if n else float("nan")
    p_two = float(min(1.0, 2.0 * min(p_better, p_worse))) if n else float("nan")
    return {
        "actual_mean": actual_mean,
        "null_mean": null_mean,
        "null_std": float(np.nanstd(draws)),
        "delta_vs_null": actual_mean - null_mean,
        "null_q05": float(np.nanpercentile(draws, 5)) if n else float("nan"),
        "null_q95": float(np.nanpercentile(draws, 95)) if n else float("nan"),
        "p_better": p_better,
        "p_worse": p_worse,
        "p_two_sided": p_two,
        "n_days": int(len(actual)),
        "n_draws": int(n_draws),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 4 安慰剂与 FDR")
    ap.add_argument("--validation-glob", default=str(ROOT / "outputs" / "validation" / "cutoff_1430_*"))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "phase4_robustness"))
    ap.add_argument("--top-n", type=int, default=50)
    ap.add_argument("--n-draws", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    dirs = sorted(Path(p) for p in glob.glob(args.validation_glob) if Path(p).is_dir())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if not dirs:
        print("[FAIL] 没有找到因子检验输出目录")
        return 2

    sig_by_name = {s.name: s for s in ALL_REGISTERED_SIGNALS}

    # 1) FDR：因子 × 年份，RankIC 与 Pearson IC 分列；显著性优先用 HAC t
    fdr_rows = []
    for d in dirs:
        year = _year_from_path(d)
        files = [("rank", d / "ic_summary.csv"), ("pearson", d / "ic_summary_pearson.csv")]
        for ic_type, path in files:
            if not path.exists():
                continue
            ic = pd.read_csv(path, index_col=0)
            for name, row in ic.iterrows():
                t_col = "ic_t_hac" if "ic_t_hac" in ic.columns and pd.notna(row.get("ic_t_hac")) else "ic_t"
                t = float(row[t_col])
                fdr_rows.append({
                    "year": year, "ic_type": ic_type, "factor": name,
                    "n_days": int(row["n_days"]), "ic_mean": float(row["ic_mean"]),
                    "ic_t": float(row["ic_t"]),
                    "ic_t_hac": float(row["ic_t_hac"]) if "ic_t_hac" in ic.columns else float("nan"),
                    "p_value": p_from_t(t),
                })
    fdr = pd.DataFrame(fdr_rows)
    fdr["q_year"] = np.nan
    fdr["q_global_within_type"] = np.nan
    for (year, ic_type), idx in fdr.groupby(["year", "ic_type"]).groups.items():
        q = benjamini_hochberg(fdr.loc[idx].set_index("factor")["p_value"])
        fdr.loc[idx, "q_year"] = fdr.loc[idx, "factor"].map(q["q"]).to_numpy()
    for ic_type, idx in fdr.groupby("ic_type").groups.items():
        q = benjamini_hochberg(fdr.loc[idx].set_index(["year", "factor"])["p_value"])
        fdr.loc[idx, "q_global_within_type"] = q["q"].to_numpy()
    q_all = benjamini_hochberg(fdr.set_index(["year", "ic_type", "factor"])["p_value"])
    fdr = fdr.set_index(["year", "ic_type", "factor"]).join(
        q_all[["q"]].rename(columns={"q": "q_global"})
    ).reset_index()
    fdr.to_csv(out / "fdr_ic_tests.csv", index=False)

    # 2) 安慰剂：S1（正向动量）与 R1（反转）
    placebo_rows = []
    for d in dirs:
        year = _year_from_path(d)
        panel = pd.read_parquet(d / "panel.parquet")
        for name in ("S1", "R1"):
            spec = sig_by_name[name]
            res = run_placebo(panel, spec, args.top_n, args.n_draws, args.seed)
            res.update({"year": year, "signal": name, "top_n": args.top_n})
            placebo_rows.append(res)
            print(year, name, {k: (round(v * 100, 3) if isinstance(v, float) and k != "p_better" else v)
                               for k, v in res.items() if k in ("actual_mean", "null_mean", "p_better")})
    placebo = pd.DataFrame(placebo_rows)[
        ["year", "signal", "top_n", "n_days", "n_draws", "actual_mean", "null_mean", "null_std",
         "delta_vs_null", "null_q05", "null_q95", "p_better", "p_worse", "p_two_sided"]
    ]
    placebo.to_csv(out / "placebo_summary.csv", index=False)

    # 汇总打印
    print("\n=== FDR（每年 9 因子，RankIC）===")
    rank_fdr = fdr[fdr["ic_type"] == "rank"]
    piv = rank_fdr.pivot(index="factor", columns="year", values="q_year")
    print(piv.round(4).to_string())
    print(f"\n输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())