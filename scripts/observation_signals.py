"""Four frozen observation variants and next-minute simulated fills."""
import csv
import json
from datetime import datetime
from decimal import Decimal as D

from tail_close.backtest.engine import CostModel
from tail_close.backtest.ledger import PortfolioLedger
from scripts.forward_observations import VERSIONS


def evaluate(history, price, baseline, breadth=None):
    if len(history) < 20 or any(not x.is_finite() or x <= 0 for x in history[-20:]):
        raise ValueError("需要前20根有效日线")
    current = history + [price]
    ma = [sum(current[-n:]) / n for n in (5, 10, 20)]
    # 今日均线高于昨日均线等价于新价格高于滚出窗口的价格。
    standard = price > ma[0] > ma[1] and price > history[-5]
    strict = standard and ma[1] > ma[2] and price > history[-10] and price > history[-20]
    market = None if breadth is None else breadth >= D("0.45")
    return ma, standard, strict, [baseline, baseline and standard,
        baseline and strict, baseline and standard and market]


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def compare(folder, *, verified_empty=False):
    date = datetime.strptime(folder.name.split("_")[-1], "%Y%m%d").date().isoformat()
    breadth = {}
    if (folder / "breadth.csv").exists():
        for x in read_csv(folder / "breadth.csv"):
            t = x["时间"]
            up, total = int(x["上涨数"]), int(x["有效数"])
            if x["日期"] != date or t in breadth or not 0 <= up <= total or total <= 0:
                raise ValueError("市场广度记录不合法")
            breadth[t] = D(up) / total
    records = read_csv(folder / "screen.csv")
    history, seen, details = {}, set(), []
    first = [{} for _ in VERSIONS]
    for r in sorted(records, key=lambda x: (x["时间"], x["证券"])):
        s, t = r["证券"], r["时间"]
        if (s, t) in seen or not "1430" <= t <= "1450":
            raise ValueError((s, t))
        seen.add((s, t))
        if r["硬条件"] != "1":
            continue
        if s not in history:
            bars = json.loads((folder / f"h{s}.json").read_text("utf8"))
            past = [b for b in bars if b["day"] < date]
            dates = [b["day"] for b in past]
            if dates != sorted(set(dates)) or not any(b["day"] == date for b in bars):
                raise ValueError(f"{s} 日期缺失、重复或乱序")
            history[s] = [D(b["close"]) for b in past]
        base = r["占比75且近30分钟不破"] == "1"
        ma, standard, strict, flags = evaluate(history[s], D(r["分钟价"]), base, breadth.get(t))
        for i, flag in enumerate(flags):
            if flag:
                first[i].setdefault(s, t)
        details.append([date, s, r["股票"], t, r["分钟价"], *ma, int(base), int(standard),
                        int(strict), breadth.get(t, ""), *["待核" if x is None else int(x) for x in flags]])
    if not records and not verified_empty:
        raise ValueError("筛选输入为空，不能认定无信号")
    summary = []
    for i, version in enumerate(VERSIONS):
        pending = any(row[11+i] == "待核" for row in details)
        status = "缺同分钟广度" if pending else "已核对"
        if i == 3 and not first[1]:
            status = "标准趋势版无候选，未触发广度判断"
        summary.append([date, version, status, len(first[i]) if not pending else "",
                        "、".join(f"{s} {t[:2]}:{t[2:]}" for s, t in first[i].items())])
    for name, header, rows in [
        ("comparison", ["日期","版本","状态","去重候选数","首次符合时间"], summary),
        ("minute_check", ["日期","证券","股票","时间","分钟价","MA5","MA10","MA20",
          "分时通过","标准趋势","严格趋势","上涨比例",*VERSIONS], details)]:
        with (folder / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)


def replay(folder):
    date = folder.name.split("_")[-1]
    records = sorted(read_csv(folder / "minute_check.csv"), key=lambda x: (x["时间"], x["证券"]))
    results = []
    for version in VERSIONS:
        book = PortfolioLedger(CostModel(), initial_cash=1_000_000, max_participation=0.10)
        seen = set()
        if any(r[version] == "待核" for r in records):
            results.append([date, version, "缺同分钟广度"])
            continue
        for r in records:
            sid, t = r["证券"], r["时间"]
            if r[version] != "1" or sid in seen:
                continue
            seen.add(sid)
            if len(book.positions) >= 5:
                results.append([date, version, "持仓上限", sid, t])
                continue
            raw = json.loads((folder / f"m{sid}.json").read_text("utf8"))["data"][sid]["data"]
            if raw["date"] != date or r["日期"].replace("-", "") != date:
                raise ValueError("日期不匹配")
            tape = {v.split()[0]: v.split()[1:] for v in raw["data"]}
            next_t = str(int(t) + 1)  # 14:30 through 14:50 only
            if next_t not in tape or t not in tape or D(tape[t][0]) != D(r["分钟价"]):
                raise ValueError((sid, t))
            scale = 1 if sid.startswith("sh68") else 100
            volume = int(D(tape[next_t][1]) - D(tape[t][1])) * scale
            price = float(tape[next_t][0])
            # Confirm the next close was strictly below an already traded price,
            # otherwise a historical limit table is required for this check.
            if price >= max(float(v[0]) for tm, v in tape.items() if "0930" <= tm <= t):
                results.append([date, version, "需核涨停价", sid, t, next_t, price, volume])
                continue
            book.open_positions(date, [sid], {sid:price}, {sid:False}, 100000,
                                entry_volume={sid:volume})
            pos = book.positions.get(sid)
            status = ("部分模拟成交" if pos.partial_fill else "模拟成交") if pos else book.trades[-1].status
            results.append([date,version,status,sid,t,next_t,price,volume,
                            pos.requested_shares if pos else book.trades[-1].requested_shares,
                            int(pos.shares) if pos else 0,
                            round(pos.buy_amount+pos.buy_fee,2) if pos else 0])
        if not seen:
            results.append([date, version, "无候选"])
    with (folder/"entry_replay.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow("日期 版本 模拟状态 证券 信号时间 入场时间 分钟价 分钟股数 申请股数 成交股数 含费支出元".split())
        for row in results:
            w.writerow(row + [""]*(11-len(row)))
