"""Offline forward observations, independent of the historical portfolio ledger.

Run with PYTHONPATH=src: python scripts/forward_observations.py work
work/sessions.csv lists 日期,下一交易日 (YYYYMMDD; blank if unknown).
Each original_YYYYMMDD/ contains entry_replay.csv and optionally
next_<sid>.json (Tencent cumulative minute data for the next trading day).
Prices are proxies. No limit, corporate action or carry-forward simulation.
"""
import csv
import json
import re
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from tail_close.backtest.engine import CostModel, buy_cost, sell_cost

VERSIONS = ("V1.0", "V1.1", "V1.2", "V1.3")
TIMES = ("0930", "0935", "0945", "1000")
FILLED = {"模拟成交", "部分模拟成交"}
COST = CostModel()


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write(path, header, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header.split())
        writer.writerows(rows)


def day(value):
    if not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError(value)
    return datetime.strptime(value, "%Y%m%d").date()


def tape_for(folder, sid, expected):
    path = folder / f"next_{sid}.json"
    if not expected or not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf8"))["data"][sid]["data"]
    if raw["date"] != expected:
        raise ValueError(f"{sid} 退出日不匹配")
    tape = {}
    scale = 1 if sid.startswith("sh68") else 100
    for line in raw["data"]:
        t, price, volume, *_ = line.split()
        shares = Decimal(volume) * scale
        if t in tape or shares < 0 or shares != int(shares):
            raise ValueError((sid, line))
        tape[t] = Decimal(price), int(shares)
    return tape


def exits(folder, row, expected):
    sid = row["证券"]
    qty = int(row["成交股数"])
    amount = float(row["分钟价"]) * (1 + COST.slippage_rate) * qty
    paid = amount + buy_cost(amount, COST)
    if qty <= 0 or not 0 < round(paid, 2) == float(row["含费支出元"]):
        raise ValueError(f"{sid} 入场成本异常")
    tape = tape_for(folder, sid, expected)
    for t in TIMES:
        previous = "0959" if t == "1000" else str(int(t) - 1).zfill(4)
        if t not in tape or (t != "0930" and previous not in tape):
            yield t, "", "", "待补行情", None
            continue
        price, cumulative = tape[t]
        volume = cumulative - (0 if t == "0930" else tape[previous][1])
        if volume < 0 or not price.is_finite() or price < 0:
            raise ValueError((sid, t))
        if volume < qty * 10 or not price:
            yield t, price, volume, "未确认全额退出", None
            continue
        gross = float(price) * (1 - COST.slippage_rate) * qty
        pnl = Decimal(str(round(gross - sell_cost(gross, COST) - paid, 2)))
        yield t, price, volume, "参考价模拟", pnl


def report(root):
    sessions = read(root / "sessions.csv")
    if not sessions:
        raise ValueError("空日历")
    details, daily = [], []
    last = None
    for session in sessions:
        date, following = session["日期"], session["下一交易日"]
        if last is not None and last != date:
            raise ValueError("日历不连续")
        if day(date).weekday() >= 5 or (following and (
                day(following) <= day(date) or day(following).weekday() >= 5)):
            raise ValueError(date)
        last = following
        folder = root / f"original_{date}"
        rows = read(folder / "entry_replay.csv")
        if {r["版本"] for r in rows} != set(VERSIONS) or any(r["日期"] != date for r in rows):
            raise ValueError(f"{date} 入场版本或日期异常")
        for version in VERSIONS:
            group = [r for r in rows if r["版本"] == version]
            if len({r["证券"] for r in group}) != len(group):
                raise ValueError("重复证券")
            for row in group:
                state, sid = row["模拟状态"], row["证券"]
                if state in ("无候选", "缺同分钟广度"):
                    if len(group) != 1 or sid:
                        raise ValueError(state)
                elif not re.fullmatch(r"(sz|sh)[0-9]{6}", sid):
                    raise ValueError(sid)
                if state not in FILLED and int(row["成交股数"] or 0):
                    raise ValueError(state)
                if state in FILLED:
                    for t, price, volume, status, net in exits(folder, row, following):
                        details.append([date, version, sid, row["成交股数"], following,
                                        t[:2]+":"+t[2:], price, volume, status, net])
            filled = sum(r["模拟状态"] in FILLED for r in group)
            pending = sum(r["模拟状态"] not in FILLED | {"持仓上限", "无候选",
                          "SKIP_SIZE", "SKIP_LIQUIDITY", "SKIP_LIMIT_UP", "SKIP_NO_VOLUME"}
                          for r in group)
            daily.append([date, version, int(group[0]["模拟状态"] == "无候选"), filled, pending])

    summary = []
    for version in VERSIONS:
        days = [r for r in daily if r[1] == version]
        for time in TIMES:
            label = time[:2]+":"+time[2:]
            records = [r for r in details if r[1] == version and r[5] == label]
            known = [r[-1] for r in records if r[-1] is not None]
            summary.append([version, label, len(days), sum(r[2] for r in days),
                            sum(r[4] for r in days), len(records), len(known),
                            len(records)-len(known), sum(known) if known else None])
    write(root / "forward_daily.csv", "日期 版本 无候选 入场笔数 待核记录", daily)
    write(root / "forward_exits.csv", "信号日 版本 证券 股数 退出日 时点 参考价 分钟股数 状态 参考净盈亏元", details)
    write(root / "forward_summary.csv", "版本 时点 观察日 无候选日 入场待核记录 入场笔数 已估算笔数 退出待核笔数 已估算净盈亏元", summary)
    return summary


if __name__ == "__main__":
    report(Path(sys.argv[1]))
