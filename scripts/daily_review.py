"""After-close research only. Run python -m scripts.daily_review ROOT [--offline YYYYMMDD]."""
import argparse
import json
import math
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path

from scripts.forward_observations import FILLED, day, read, report, write
from scripts.observation_signals import compare, replay

QUOTE = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
         "Market_Center.getHQNodeData?page={}&num=100&sort=changepercent&asc=0"
         "&node=hs_a&symbol=&_s_r_a=page")
HISTORY = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "CN_MarketData.getKLineData?symbol={}&scale=240&ma=no&datalen=30")
MINUTE = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={}"
GRID = [f"{m//60:02}{m%60:02}" for m in (*range(571, 691), *range(781, 901))]
HEADER = ("证券 股票 时间 分钟价 涨幅% 换手% 量比 总市值亿 流通市值亿 均价 偏离% "
          "站上占比% 近30分钟最低偏离% 最近涨停 硬条件 全程不破 占比75且近30分钟不破 收盘价")


def fetch(path, url, offline):
    if offline or path.exists():
        return json.loads(path.read_text(encoding="utf8"))
    for attempt in range(3):
        try:
            raw = subprocess.run(["curl", "-fsS", "--max-time", "15", url],
                                 check=True, capture_output=True).stdout
            value = json.loads(raw.decode("utf8"))
            path.write_bytes(raw)
            return value
        except (subprocess.CalledProcessError, ValueError) as exc:
            if isinstance(exc, subprocess.CalledProcessError) and b"501" in exc.stderr:
                raise ValueError(f"接口拒绝访问 {path.name}，请检查同日数据") from exc
            if attempt == 2:
                raise ValueError(f"采集失败 {path.name}") from exc
            time.sleep(1 + attempt)


def universe(folder, offline):
    seen, stocks = set(), []
    for page in range(1, 101):
        data = fetch(folder / f"sina{page}.json", QUOTE.format(page), offline)
        if not isinstance(data, list) or len(data) > 100:
            raise ValueError("行情分页异常")
        for row in data:
            sid = row["symbol"]
            if sid in seen:
                raise ValueError(f"行情分页重复 {sid}")
            seen.add(sid)
            if re.fullmatch("(sh|sz)[0-9]{6}", sid) and all(
                    float(row[k]) > 0 for k in ("trade", "volume", "settlement")):
                stocks.append(row)
        if len(data) < 100:
            if len(stocks) < 4000:
                raise ValueError("沪深行情覆盖异常")
            return stocks
    raise ValueError("行情分页未结束")


def eligible(r):
    prev = float(r["settlement"])
    return (float(r["high"]) / prev >= 1.02994 and float(r["low"]) / prev <= 1.05006
            and float(r["turnoverratio"]) >= 4.99
            and any(49.99 <= float(r[k])/10000*prev*m/float(r["trade"]) <= 200.01
                    for k in ("mktcap", "nmc") for m in (1.03, 1.05)))


def snapshot(r, bars, raw, date, hit):
    sid = r["symbol"]
    scale = 1 if sid.startswith("sh68") else 100
    tape = {}
    for line in raw["data"]:
        t, px, vol, amt = line.split()
        if t in tape:
            raise ValueError(f"{sid} 分钟重复 {t}")
        tape[t] = float(px), float(vol)*scale, float(amt)
    if raw["date"] != date or not tape.keys() >= set(GRID):
        raise ValueError(f"{sid} 分钟日期或覆盖异常")
    close, volume = float(r["trade"]), float(r["volume"])
    if abs(tape["1500"][0]-close) >= .001 or abs(tape["1500"][1]/volume-1) >= .005:
        raise ValueError(f"{sid} 收盘量价不符")
    avg = sum(float(b["volume"]) for b in bars[-6:-1])/5
    if len(bars) < 6 or avg <= 0:
        raise ValueError(f"{sid} 量比缺历史")
    diff, rows = [], []
    last = 0
    for n, t in enumerate(GRID, 1):
        p, v, amount = tape[t]
        if not all(math.isfinite(x) and x > 0 for x in tape[t]) or v < last:
            raise ValueError((sid, t))
        last = v
        diff.append(p/(amount/v)-1)
        ratio = p/float(r["settlement"])
        if not ("1430" <= t <= "1450" and 1.03-1e-8 <= ratio <= 1.05+1e-8):
            continue
        turn = v/volume*float(r["turnoverratio"])
        vr = v*240/(avg*n)
        cap, free = [float(r[k])/10000*p/close for k in ("mktcap", "nmc")]
        above = sum(x >= 0 for x in diff)/n
        low = min(diff[-30:])
        hard = 5 <= turn <= 10 and vr > 1 and (50 <= cap <= 200 or 50 <= free <= 200)
        rows.append([sid, r["name"], t, p, round((ratio-1)*100, 3), round(turn, 4),
                     round(vr, 4), round(cap, 2), round(free, 2), round(amount/v, 4),
                     round(diff[-1]*100, 3), round(above*100, 3), round(low*100, 3),
                     hit, int(hard), int(hard and min(diff) >= 0),
                     int(hard and above >= .75 and low >= 0), close])
    return rows


def screen(folder, date, offline):
    stocks = universe(folder, offline)
    selected = [r for r in stocks if eligible(r)]

    def check(r):
        sid = r["symbol"]
        bars = fetch(folder / f"h{sid}.json", HISTORY.format(sid), offline)
        dates = [b["day"] for b in bars]
        if not dates or dates != sorted(set(dates)) or dates[-1] != day(date).isoformat():
            raise ValueError(f"{sid} 非当日行情或日线异常")
        prev = dates[-2].replace("-", "") if len(dates) >= 2 else ""
        factor = D("1.2") if sid[2:4] in ("30", "68") else D("1.1")
        hits = [b["day"] for a, b in zip(bars[:-2][-20:], bars[1:-1][-20:])
                if D(b["close"]) == (D(a["close"])*factor).quantize(D(".01"), ROUND_HALF_UP)]
        if not hits:
            return prev, [], "历史不足且未见涨停" if len(bars) < 22 else "近20日无推算涨停"
        raw = fetch(folder / f"m{sid}.json", MINUTE.format(sid), offline)["data"][sid]["data"]
        rows = snapshot(r, bars, raw, date, hits[-1])
        if not rows:
            reason = "尾盘涨幅不符"
        elif not any(x[14] for x in rows):
            reason = "换手量比或市值不符"
        elif not any(x[16] for x in rows):
            reason = "分时均价不符"
        else:
            reason = "原始版通过"
        return prev, rows, reason

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(check, selected))
    prev = max((x[0] for x in results), default="")
    if not prev or sum(x[0] == prev for x in results) < 2:
        raise ValueError("无法核对上一交易日")
    rows = [row for _, items, _ in results for row in items]
    write(folder / "screen.csv", HEADER, rows)
    reasons = {r["symbol"]: result[2] for r, result in zip(selected, results)}
    write(folder / "reasons.csv", "证券 股票 原始版结果",
          ([r["symbol"], r["name"], reasons.get(r["symbol"], "日内范围预筛未通过")]
           for r in stocks))
    compare(folder, verified_empty=not rows)
    replay(folder)
    return prev


def run(root, date, offline=False):
    if day(date).weekday() >= 5:
        raise ValueError("周末不采集")
    root.mkdir(parents=True, exist_ok=True)
    calendar = root / "sessions.csv"
    sessions = read(calendar) if calendar.exists() else []
    if sessions and sessions[-1]["日期"] == date:
        if not offline:
            print("当日已完成，使用 --offline 重算")
            return
        sessions.pop()
    if sessions and sessions[-1]["日期"] >= date:
        raise ValueError("只允许追加或重算末日")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        folder = stage / f"original_{date}"
        folder.mkdir()
        source = root / folder.name
        # Online runs can reuse only date-checked, close-reconciled minute tapes.
        for path in source.glob("*.json" if offline else "m??[0-9]*.json"):
            shutil.copyfile(path, folder / path.name)
        if (source / "breadth.csv").exists():
            shutil.copyfile(source / "breadth.csv", folder / "breadth.csv")
        prev = screen(folder, date, offline)
        if sessions:
            last = sessions[-1]
            if last["日期"] != prev or last["下一交易日"] not in ("", date):
                raise ValueError(f"交易日缺口，行情推算前一日为 {prev}")
            last["下一交易日"] = date
        for session in sessions:
            old = stage / ("original_" + day(session["日期"]).strftime("%Y%m%d"))
            old.mkdir()
            original = root / old.name
            shutil.copyfile(original / "entry_replay.csv", old / "entry_replay.csv")
            for path in original.glob("next_*.json"):
                shutil.copyfile(path, old / path.name)
            if session["日期"] == prev:
                for row in read(old / "entry_replay.csv"):
                    if row["模拟状态"] not in FILLED:
                        continue
                    sid = row["证券"]
                    if not re.fullmatch("(sh|sz)[0-9]{6}", sid):
                        raise ValueError(sid)
                    dest = old / f"next_{sid}.json"
                    if not dest.exists():
                        if (folder / f"m{sid}.json").exists():
                            shutil.copyfile(folder / f"m{sid}.json", dest)
                        elif not offline:
                            fetch(dest, MINUTE.format(sid), False)
        sessions.append({"日期": date, "下一交易日": ""})
        write(stage / "sessions.csv", "日期 下一交易日",
              ((s["日期"], s["下一交易日"]) for s in sessions))
        report(stage)
        # Only publish after every validation succeeds. Commit calendar last.
        source.mkdir(exist_ok=True)
        for path in folder.iterdir():
            if path.suffix == ".csv" or (not offline and not path.name.startswith("m")) or not (source / path.name).exists():
                path.replace(source / path.name)
        for path in (stage / f"original_{prev}").glob("next_*.json"):
            target = root / path.parent.name / path.name
            if not target.exists():
                path.replace(target)
        for path in stage.glob("forward_*.csv"):
            path.replace(root / path.name)
        (stage / "sessions.csv").replace(calendar)
        print(date, "观察日", len(sessions), source / "comparison.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--offline", metavar="YYYYMMDD")
    args = parser.parse_args()
    now = datetime.now(timezone(timedelta(hours=8)))
    if not args.offline and (now.hour, now.minute) < (16, 0):
        parser.error("北京时间16:00后运行")
    run(args.root, args.offline or now.strftime("%Y%m%d"), bool(args.offline))
