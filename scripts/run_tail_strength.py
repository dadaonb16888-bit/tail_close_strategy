"""Run all four tail-strength variants with official point-in-time sidecars."""
import argparse
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tail_close.backtest.tail_strength import run
from tail_close.config import cost_model_from_config, load_config
from tail_close.providers.offline_jinyue import OfflineDataset


def load(ds, pit, day, warm):
    context = pd.read_parquet(pit / f"{day}.parquet")
    if not context.trade_date.astype(str).eq(day).all():
        raise ValueError(f"{day}: context date mismatch")
    daily = ds.load_daily_day(day)
    if not daily.trade_date.eq(day).all():
        raise ValueError(f"{day}: daily date mismatch")
    columns = ["security_id", "is_st", "suspended", "pre_close", "up_limit",
               "down_limit", "float_shares", "total_shares", "adj_factor"]
    meta = context[columns].set_index("security_id", verify_integrity=True)
    if not meta.suspended.isin([True, False]).all() or not meta.is_st.dropna().isin([True,False]).all():
        raise ValueError(f"{day}: invalid status flags")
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
    args = p.parse_args()
    ds = OfflineDataset(args.root)
    if not ds.available():
        p.error("missing offline daily/minute archives")
    days = (args.pit / "calendar.txt").read_text("utf-8-sig").split()
    run(days, args.start, args.end, lambda d,w: load(ds,args.pit,d,w),
        args.out, cost_model_from_config(load_config(args.config)))


if __name__ == "__main__":
    main()
