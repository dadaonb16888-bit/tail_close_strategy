"""Run all four tail-strength variants with official point-in-time sidecars."""
import argparse
import json
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tail_close.backtest.tail_strength import run
from tail_close.data.tail_inputs import calendar, inspect_inputs, normalize, prepare
from tail_close.config import cost_model_from_config, load_config
from tail_close.providers.offline_jinyue import OfflineDataset


def load(ds, pit, day, warm):
    context = normalize(pd.read_parquet(pit / f"{day}.parquet"))
    if not context.trade_date.astype(str).eq(day).all():
        raise ValueError(f"{day}: context date mismatch")
    daily = ds.load_daily_day(day)
    if not daily.trade_date.eq(day).all():
        raise ValueError(f"{day}: daily date mismatch")
    columns = ["security_id", "is_st", "suspended", "pre_close", "up_limit",
               "down_limit", "float_shares", "total_shares", "adj_factor"]
    meta = context[columns].set_index("security_id", verify_integrity=True)

    daily = daily.set_index("security_id", verify_integrity=True)
    if not daily.index.isin(meta.index).all():
        raise ValueError(f"{day}: incomplete historical identity")
    meta = meta.join(daily[["open","close","volume"]])
    if meta.loc[~meta.suspended.astype(bool), ["open","close","volume"]].isna().any().any():
        raise ValueError(f"{day}: missing daily rows")
    if warm:
        return meta, None
    bars = ds.load_minute_day(day)
    if not bars.timestamp.dt.strftime("%Y%m%d").eq(day).all():
        raise ValueError(f"{day}: minute date mismatch")
    bars["clock"] = bars.timestamp.dt.strftime("%H:%M")
    return meta, bars.set_index(["security_id","clock"])[["close","volume","amount"]]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("root","pit","out"):
        p.add_argument("--"+field, type=Path, required=True)
    p.add_argument("--start", default="20240101")
    p.add_argument("--end", default="20241231")
    p.add_argument("--config")
    p.add_argument("--context-source", type=Path, help="import CSV or parquet into a new PIT folder")
    p.add_argument("--calendar", type=Path, help="independent YYYYMMDD calendar for import")
    p.add_argument("--check-only", action="store_true", help="inventory input files and write diagnostics")
    args = p.parse_args()
    if bool(args.context_source) != bool(args.calendar):
        p.error("pass both --context-source and --calendar")
    if args.context_source:
        prepare(args.context_source, args.calendar, args.pit)
    ds = OfflineDataset(args.root)
    report = inspect_inputs(ds,args.pit,args.start,args.end)
    if args.check_only or not report["ready"]:
        args.out.mkdir(parents=True, exist_ok=False)
        result = args.out / "inventory.json"
        result.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print(result, "ready" if report["ready"] else "blocked")
        if not report["ready"]:
            raise SystemExit(2)
        return
    days = calendar(args.pit / "calendar.txt")
    run(days, args.start, args.end, lambda d,w: load(ds,args.pit,d,w),
        args.out, cost_model_from_config(load_config(args.config)))


if __name__ == "__main__":
    main()
