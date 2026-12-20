"""Phase 0 正式样本审计：20 只股票 × 3 个年份 × 多个交易日。

只做"取数 + 度量 + 落盘"，不做任何策略计算。输出：
  outputs/data_audit/sample_metrics.csv   每个 (股票, 交易日) 一行的度量
  outputs/data_audit/sample_summary.json  汇总

用法：
  python scripts/run_phase0_audit.py
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tail_close.data.sessions import IN_SCOPE_BOARDS, board_of  # noqa: E402
from tail_close.providers.offline_jinyue import OfflineDataset  # noqa: E402

DATA_ROOT = Path(r"D:\BaiduNetdiskDownload\股票")
OUT = Path(__file__).resolve().parents[1] / "outputs" / "data_audit"

# 每个年份挑 4 个交易日：年初、季末、年中、年末，避开 1 月流动性与 12 月末结账的极端
PLAN = {
    2015: ["20150105", "20150415", "20150708", "20151231"],
    2020: ["20200106", "20200415", "20200708", "20201231"],
    2024: ["20240102", "20240415", "20240708", "20241231"],
}
TAIL_CLOCKS = ["14:57", "14:58", "14:59", "15:00"]


def board_group(code: str) -> str:
    if code.startswith(("688", "689")):
        return "STAR"
    if code.startswith(("300", "301")):
        return "CHINEXT"
    if code.startswith(("600", "601", "603", "605")):
        return "SH_MAIN"
    if code.startswith(("000", "001", "002", "003")):
        return "SZ_MAIN"
    return "OTHER"


def pick_sample(daily: pd.DataFrame) -> list[str]:
    """按板块 + 流动性分层抽 20 只：每个板块取 成交额 头部2 / 中位2 / 尾部1。"""
    picked: list[str] = []
    for grp in ("SH_MAIN", "SZ_MAIN", "CHINEXT", "STAR"):
        sub = daily[daily["security_id"].map(board_group) == grp]
        sub = sub[sub["amount"] > 0].sort_values("amount", ascending=False)
        if sub.empty:
            continue
        n = len(sub)
        idx = [0, min(1, n - 1), n // 2, min(n // 2 + 1, n - 1), n - 1]
        picked += [sub["security_id"].iloc[i] for i in idx]
    picked = list(dict.fromkeys(picked))
    if len(picked) < 20:  # 2015 年尚无科创板，用全市场成交额头部补齐
        rest = daily[daily["amount"] > 0].sort_values("amount", ascending=False)["security_id"]
        for code in rest:
            if len(picked) >= 20:
                break
            if code not in picked and board_of(code) in IN_SCOPE_BOARDS:
                picked.append(code)
    return picked[:20]


def main() -> None:
    ds = OfflineDataset(DATA_ROOT)
    OUT.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    pools: dict[int, list[str]] = {}

    for year, days in PLAN.items():
        ref = ds.load_daily_day(days[0])
        ref = ref[ref["security_id"].map(lambda s: board_of(s) in IN_SCOPE_BOARDS)]
        sample = pick_sample(ref)
        pools[year] = sample
        print(f"[{year}] 样本 {len(sample)} 只: {sample}", flush=True)

        for day in days:
            minute = ds.load_minute_day(day, year)
            daily = ds.load_daily_day(day)
            daily = daily[daily["security_id"].map(lambda s: board_of(s) in IN_SCOPE_BOARDS)]
            dmap = daily.set_index("security_id")
            clocks = minute["timestamp"].dt.strftime("%H:%M")

            for code in sample:
                m = minute[minute["security_id"] == code]
                d = dmap.loc[code] if code in dmap.index else None
                r: dict = {
                    "year": year,
                    "trade_date": day,
                    "security_id": code,
                    "board": board_of(code).value,
                    "board_group": board_group(code),
                    "in_daily": d is not None,
                }
                if m.empty:
                    r["status"] = "MISSING_IN_MINUTE"
                else:
                    mc = m["timestamp"].dt.strftime("%H:%M")
                    r["status"] = "OK"
                    r["bars"] = len(m)
                    r["first_clock"] = mc.iloc[0]
                    r["last_clock"] = mc.iloc[-1]
                    r["minute_volume"] = float(pd.to_numeric(m["volume"], errors="coerce").fillna(0).sum())
                    r["minute_amount"] = float(pd.to_numeric(m["amount"], errors="coerce").fillna(0).sum())
                    o = m[mc == "09:30"]
                    if len(o):
                        o = o.iloc[0]
                        r["open_bar_single_price"] = bool(
                            o["open"] == o["high"] == o["low"] == o["close"]
                        )
                    for c in TAIL_CLOCKS:
                        seg = m[mc == c]
                        r[f"vol_{c.replace(':', '')}"] = (
                            float(pd.to_numeric(seg["volume"], errors="coerce").fillna(0).sum())
                            if len(seg) else None
                        )
                if d is not None:
                    r["daily_volume"] = float(d["volume"])
                    r["daily_amount"] = float(d["amount"])
                    r["adj_factor"] = float(d["adj_factor"])
                    r["daily_close"] = float(d["close"])
                    if r.get("status") == "OK" and r["daily_amount"] > 0:
                        r["vol_ratio"] = r["minute_volume"] / r["daily_volume"] if r["daily_volume"] else None
                        r["amt_ratio"] = r["minute_amount"] / r["daily_amount"]
                rows.append(r)
            print(f"  {day} 完成，累计 {len(rows)} 行", flush=True)

    df = pd.DataFrame(rows)
    df.to_csv(OUT / "sample_metrics.csv", index=False, encoding="utf-8-sig")

    both = df[(df["status"] == "OK") & df["in_daily"] & df.get("amt_ratio").notna()] if "amt_ratio" in df else df.iloc[0:0]
    summary = {
        "data_root": str(DATA_ROOT),
        "years": list(PLAN),
        "trading_days": PLAN,
        "sample_pools": pools,
        "rows": int(len(df)),
        "status_counts": df["status"].value_counts().to_dict(),
        "bars_per_day_seen": sorted({int(x) for x in df["bars"].dropna().unique()}) if "bars" in df else [],
        "first_clock": df["first_clock"].dropna().unique().tolist() if "first_clock" in df else [],
        "last_clock": df["last_clock"].dropna().unique().tolist() if "last_clock" in df else [],
        "open_bar_single_price_share": (
            float(df["open_bar_single_price"].dropna().mean()) if "open_bar_single_price" in df else None
        ),
        "amt_ratio": {
            "count": int(len(both)),
            "min": float(both["amt_ratio"].min()) if len(both) else None,
            "max": float(both["amt_ratio"].max()) if len(both) else None,
        },
        "vol_ratio": {
            "min": float(both["vol_ratio"].dropna().min()) if len(both) and both["vol_ratio"].notna().any() else None,
            "max": float(both["vol_ratio"].dropna().max()) if len(both) and both["vol_ratio"].notna().any() else None,
        },
        "tail_nonzero_by_year": {
            str(y): {
                c: float((df.loc[df["year"] == y, f"vol_{c.replace(':', '')}"] > 0).mean())
                for c in TAIL_CLOCKS
            }
            for y in PLAN
        },
        "adj_factor_range": {
            str(y): [
                float(df.loc[df["year"] == y, "adj_factor"].min()),
                float(df.loc[df["year"] == y, "adj_factor"].max()),
            ]
            for y in PLAN
        },
    }
    (OUT / "sample_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()