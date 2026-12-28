"""Historical point-in-time imports and offline archive inventory for tail strength."""
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import numpy as np
import pandas as pd

from tail_close.data.sessions import IN_SCOPE_BOARDS, board_of

NUMERIC = ["pre_close", "up_limit", "down_limit", "float_shares", "total_shares", "adj_factor"]
COLUMNS = ["trade_date", "security_id", "is_st", "suspended", *NUMERIC]


def calendar(path):
    days = Path(path).read_text("utf-8-sig").split()
    if not days or days != sorted(set(days)):
        raise ValueError("empty, duplicate or unordered calendar")
    for d in days:
        if len(d) != 8 or datetime.strptime(d, "%Y%m%d").strftime("%Y%m%d") != d:
            raise ValueError(f"invalid calendar date {d}")
    return days


def normalize(frame):
    missing = set(COLUMNS) - set(frame.columns)
    if missing:
        raise ValueError(f"missing point-in-time fields: {sorted(missing)}")
    data = frame[COLUMNS].copy()
    data["trade_date"] = data.trade_date.astype(str)
    codes = data.security_id
    if not codes.map(lambda x: isinstance(x,str) and x.strip() == x).all():
        raise ValueError("preserve security_id as text, including leading zeros")
    if any(board_of(s) not in IN_SCOPE_BOARDS for s in codes.unique()):
        raise ValueError("unexpected security_id or exchange")
    if data.empty or data.duplicated(["trade_date", "security_id"]).any():
        raise ValueError("empty context or duplicate security-day")
    for col in ("is_st","suspended"):
        flags = data[col].astype("string").str.lower()
        if not flags.dropna().isin(["true","false","1","0","1.0","0.0"]).all():
            raise ValueError(f"invalid {col}")
        data[col] = flags.isin(["true","1","1.0"]).astype("boolean").mask(flags.isna())
    if data.suspended.isna().any():
        raise ValueError("unknown suspension status")
    data["suspended"] = data.suspended.astype(bool)
    for c in NUMERIC:
        values = pd.to_numeric(data[c],errors="raise").astype(float)
        if (values.notna() & (~np.isfinite(values) | (values <= 0))).any():
            raise ValueError(f"invalid {c}; missing values must be null")
        data[c] = values
    if (data.float_shares > data.total_shares).any() or (data.up_limit <= data.down_limit).any():
        raise ValueError("inconsistent shares or price limits")
    return data


def prepare(source, dates, pit):
    days = calendar(dates)
    frame = (pd.read_parquet(source) if source.suffix.lower() == ".parquet"
             else pd.read_csv(source, dtype={"security_id":str,"trade_date":str}, encoding="utf-8-sig"))
    data = normalize(frame)
    if set(data.trade_date) != set(days):
        raise ValueError("context and independent calendar have different dates")
    pit.mkdir(parents=True, exist_ok=False)
    stats = []
    for d, part in data.groupby("trade_date"):
        part = part.sort_values("security_id")
        part.to_parquet(pit/f"{d}.parquet", index=False)
        stats.append(dict(day=d, rows=len(part), unknown_st=int(part.is_st.isna().sum()),
                          suspended=int(part.suspended.sum()),
                          missing_numeric=int(part[NUMERIC].isna().any(axis=1).sum())))
    pd.DataFrame(stats).to_csv(pit/"coverage.csv", index=False)
    digest = sha256()
    with source.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    (pit/"source.sha256").write_text(digest.hexdigest(), encoding="ascii")
    (pit/"calendar.txt").write_text("\n".join(days)+"\n", encoding="ascii")


def inspect_inputs(ds, pit, start, end):
    for value in (start,end):
        if len(value) != 8 or datetime.strptime(value,"%Y%m%d").strftime("%Y%m%d") != value:
            raise ValueError("expected YYYYMMDD")
    if start > end:
        raise ValueError("start after end")
    errors = []
    report = dict(start=start, end=end, errors=errors, scope="file_inventory_only")
    dates = pit/"calendar.txt"
    try:
        days = calendar(dates)
    except (OSError,ValueError) as exc:
        errors.append(str(exc))
        days = []
    chosen = [i for i,d in enumerate(days) if start <= d <= end]
    if not chosen or chosen[0] < 21 or chosen[-1]+1 >= len(days):
        errors.append("need signal dates, 21 prior sessions and at least one exit session")
    report["signal_days"] = len(chosen)
    need = days[max(0,chosen[0]-21):chosen[-1]+2] if chosen else []
    minutes = days[chosen[0]:chosen[-1]+2] if chosen else []
    report["missing_context"] = [d for d in need if not (pit/f"{d}.parquet").is_file()]
    if report["missing_context"]:
        errors.append("missing context partitions")

    def members(path):
        try:
            with ZipFile(path) as z:
                return Counter(z.namelist())
        except (OSError,BadZipFile) as exc:
            errors.append(f"{path}: {exc}")
            return Counter()

    daily = members(ds.daily_zip)
    report["bad_daily"] = [d for d in need if daily[f"1d_price/{d}.parquet"] != 1]
    if report["bad_daily"]:
        errors.append("missing or duplicate daily members")
    actual = {n[9:-8] for n in daily if n.startswith("1d_price/") and n.endswith(".parquet")}
    known = set(days)
    extra = sorted(d for d in actual if (start <= d <= end or
                   (need and need[0] <= d <= need[-1])) and d not in known)
    if extra:
        errors.append(f"calendar omits daily archive dates: {extra[:10]}")
    bad = []
    years = sorted({d[:4] for d in minutes}) or [str(y) for y in range(int(start[:4]),int(end[:4])+1)]
    for year in years:
        index = members(ds.minute_dir/f"{year}.zip")
        bad.extend(d for d in minutes if d.startswith(year) and index[f"{d}.parquet"] != 1)
    report["bad_minute"] = bad
    if bad:
        errors.append("missing or duplicate minute members")
    report["ready"] = not errors
    return report
