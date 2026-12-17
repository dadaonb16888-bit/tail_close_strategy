"""Phase 5：一次读取每日数据，同时评估多个回测场景（避免重复解压 zip）。

覆盖：
- S1 / S2 / S3 三信号对比（top_n=50, exit=next_open）
- S1 top_n × 卖出规则 敏感性（top_n 20/30/50/80/100 × next_open/next_close）
- 未知 ST 双池 A/B（keep / drop_unknown_st）
- 板块×流通市值中性化（--neutralize 等价）
- 单一现金账户约束（--cash-constrained 等价）

每个场景使用独立的 PortfolioLedger，逐日严格按「先卖旧持仓（T+1），再生成当日信号买入」执行。
用法：
    .venv\\Scripts\\python.exe scripts\\run_batch_suite.py --start 20240102 --end 20241231
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.analysis.robustness import cost_scenario  # noqa: E402
from tail_close.analysis.stats import bootstrap_ci, newey_west_t  # noqa: E402
from tail_close.backtest.engine import CostModel  # noqa: E402
from tail_close.backtest.ledger import PortfolioLedger, daily_summary_from_trades  # noqa: E402
from tail_close.backtest.metrics import daily_portfolio_returns, performance_stats  # noqa: E402
from tail_close.backtest.pipeline import (  # noqa: E402
    _daily_panel,
    _exit_prices_and_blocked,
    _limit_table_for,
    _mktcap_table_for,
    _minute_standardize,
    _pre_close,
    _round_limit,
    limit_rate,
)
from tail_close.data.limits import limit_series  # noqa: E402
from tail_close.data.market_cap import float_mv_series  # noqa: E402
from tail_close.data.sessions import board_of  # noqa: E402
from tail_close.data.tail_slice import extract_tail_slice  # noqa: E402
from tail_close.data.universe import build_tradable_pool  # noqa: E402
from tail_close.factors.tail_factors import compute_tail_factors  # noqa: E402
from tail_close.providers.offline_jinyue import DEFAULT_ROOT, OfflineDataset  # noqa: E402
from tail_close.signals.definitions import (  # noqa: E402
    R1, R2, R3, S1, S2, S3, composite_score, select_top,
)

SIGNALS = {"S1": S1, "S2": S2, "S3": S3, "R1": R1, "R2": R2, "R3": R3}


@dataclass
class Scenario:
    name: str
    signal: str
    top_n: int = 50
    exit_rule: str = "next_open"
    drop_unknown_st: bool = False
    neutral: bool = False
    cash_constrained: bool = False
    capital: float = 1_000_000.0
    group: str = ""


def build_scenarios(only_compare: bool = False, signal_set: str = "momentum") -> list[Scenario]:
    sc: list[Scenario] = []
    names = ("R1", "R2", "R3") if signal_set == "reversal" else ("S1", "S2", "S3")
    # 1) 三信号对比
    for s in names:
        sc.append(Scenario(f"cmp_{s}_top50_open", s, 50, "next_open", group="compare"))
    if only_compare:
        return sc
    # 2) 参数敏感性：S1 top_n × exit
    for n in (20, 30, 50, 80, 100):
        for ex in ("next_open", "next_close"):
            sc.append(Scenario(f"sens_S1_top{n}_{ex}", "S1", n, ex, group="sensitivity"))
    # 3) 未知 ST 双池 A/B（keep 即 cmp_S1；drop 单独）
    sc.append(Scenario("st_ab_drop_unknown", "S1", 50, "next_open", drop_unknown_st=True, group="st_ab"))
    # 4) 板块×流通市值中性化
    sc.append(Scenario("neutral_S1_top50_open", "S1", 50, "next_open", neutral=True, group="neutral"))
    # 5) 单一现金账户约束
    sc.append(Scenario("cash_S1_top50_open", "S1", 50, "next_open", cash_constrained=True, group="cash"))
    return sc


def _entry_label(spec) -> str:
    return (datetime(2000, 1, 1, spec.cutoff.hour, spec.cutoff.minute) + timedelta(minutes=1)).strftime("%H:%M")


def _entry_blocked(tail, entry_label, up_day, daily_day, day):
    entry_rows = tail[tail["timestamp"].dt.strftime("%H:%M") == entry_label].set_index("security_id")
    entry_price = entry_rows["close"].astype(float)
    up_limits = up_day.reindex(entry_price.index)
    blocked = pd.Series(False, index=entry_price.index)
    for sid in entry_price.index:
        up = up_limits.get(sid, float("nan"))
        if pd.isna(up) or float(up) <= 0:
            pre_close = _pre_close(daily_day, sid)
            if pd.notna(pre_close) and pre_close > 0:
                up = _round_limit(pre_close, limit_rate(board_of(sid), day))
        if pd.notna(up) and float(up) > 0:
            blocked.loc[sid] = float(entry_price.loc[sid]) >= float(up) - 1e-6
    return entry_price, blocked


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 5 批量回测套件")
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--out", default=str(ROOT / "outputs" / "phase5"))
    ap.add_argument("--only-compare", action="store_true", help="只跑三信号对比（用于多年份/样本外验收）")
    ap.add_argument("--signal-set", choices=["momentum", "reversal"], default="momentum",
                    help="momentum=S1/S2/S3；reversal=R1/R2/R3（仅配合 --only-compare 生效）")
    args = ap.parse_args()

    ds = OfflineDataset(root=args.root)
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{args.root}")
        return 2

    st_dir = ROOT / "data" / "metadata" / "st_table"
    limit_dir = st_dir.parent / "limit_price"
    mktcap_dir = st_dir.parent / "mktcap"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    scenarios = build_scenarios(only_compare=args.only_compare, signal_set=args.signal_set)
    state = {}
    for sc in scenarios:
        spec = replace(SIGNALS[sc.signal], top_n=sc.top_n)
        state[sc.name] = {
            "sc": sc,
            "spec": spec,
            "ledger": PortfolioLedger(CostModel(), initial_cash=sc.capital if sc.cash_constrained else None),
        }

    days = [d for d in ds.daily_days() if args.start <= d <= args.end]
    limit_cache: dict = {}
    mktcap_cache: dict = {}
    cutoffs = sorted({state[n]["spec"].cutoff_str for n in state})
    t0 = pd.Timestamp.now()

    for i in range(1, len(days) - 1):
        day = days[i]
        prev_day = days[i - 1]
        minute_day = _minute_standardize(ds.load_minute_day(day, int(day[:4])))
        daily_day = _daily_panel(ds.load_daily_day(day))
        daily_prev = _daily_panel(ds.load_daily_day(prev_day))
        limit_table = _limit_table_for(limit_dir, day[:4], limit_cache)
        up_day, down_day = limit_series(limit_table, day, daily_day.index)
        exits = {
            "next_open": _exit_prices_and_blocked(daily_day, "open", day, down_day),
            "next_close": _exit_prices_and_blocked(daily_day, "close", day, down_day),
        }
        tail = extract_tail_slice(minute_day)

        # 先卖出旧持仓（所有场景，按各自 exit_rule）
        for st in state.values():
            ep, eb = exits[st["sc"].exit_rule]
            st["ledger"].try_close(day, ep, eb)

        if tail.empty:
            continue

        pool = build_tradable_pool(
            minute_day, daily_day.reset_index(), st_dir, day,
            exclude_st=True, drop_unknown_st=False,
        ).set_index("security_id")
        eligible_keep = pool["tradable"]
        eligible_drop = pool["tradable"] & pool["st_known"]

        prev_daily_vol = daily_prev[["volume", "amount"]].copy()
        factors = {
            c: compute_tail_factors(tail, c, prev_daily=prev_daily_vol)
            for c in cutoffs
        }
        entry_info = {}
        for c in cutoffs:
            spec_c = next(s for s in (S1, S2, S3) if s.cutoff_str == c)
            entry_info[c] = _entry_blocked(tail, _entry_label(spec_c), up_day, daily_day, day)
        # 板块中性化上下文始终构建；有历史流通市值时再补 float_mv 做 板块×市值 中性化
        neutral_ctx = pd.DataFrame({"board": pool["board"]})
        mktcap_tab = _mktcap_table_for(mktcap_dir, day[:4], mktcap_cache)
        if mktcap_tab is not None and "close" in daily_day.columns:
            close = daily_day["close"].astype(float).reindex(neutral_ctx.index)
            neutral_ctx["float_mv"] = float_mv_series(mktcap_tab, day, close, neutral_ctx.index)

        for st in state.values():
            sc, spec, ledger = st["sc"], st["spec"], st["ledger"]
            fac = factors[spec.cutoff_str]
            if fac.empty:
                continue
            ctx = neutral_ctx if sc.neutral else None
            if sc.neutral and neutral_ctx is not None:
                ctx = neutral_ctx.copy()
                if "float_mv" not in ctx.columns:
                    ctx = ctx.drop(columns=["float_mv"], errors="ignore")
            score = composite_score(fac, spec, context=ctx)
            eligible = eligible_drop if sc.drop_unknown_st else eligible_keep
            sel = select_top(score, spec.top_n, eligible=eligible)
            selected = sel.index[sel == 1].tolist()
            if not selected:
                continue
            entry_price, entry_blocked = entry_info[spec.cutoff_str]
            if sc.cash_constrained:
                budget = max(ledger.cash, 0.0) / len(selected)
            else:
                budget = sc.capital / len(selected)
            ledger.open_positions(day, selected, entry_price, entry_blocked, budget)

        if (i % 20 == 0) or i == len(days) - 2:
            print(f"[{pd.Timestamp.now()-t0}] day {i}/{len(days)-2} {day}", flush=True)

    # 最后一日只卖不买
    if len(days) >= 3:
        last_day = days[-1]
        daily_last = _daily_panel(ds.load_daily_day(last_day))
        limit_table_last = _limit_table_for(limit_dir, last_day[:4], limit_cache)
        _, down_last = limit_series(limit_table_last, last_day, daily_last.index)
        last_exits = {
            "next_open": _exit_prices_and_blocked(daily_last, "open", last_day, down_last),
            "next_close": _exit_prices_and_blocked(daily_last, "close", last_day, down_last),
        }
        for st in state.values():
            ep, eb = last_exits[st["sc"].exit_rule]
            st["ledger"].try_close(last_day, ep, eb)

    summary = {}
    for st in state.values():
        sc, ledger = st["sc"], st["ledger"]
        ledger.mark_open_at_end()
        trades = ledger.to_frame()
        daily = daily_summary_from_trades(trades)
        d = out / sc.name
        d.mkdir(parents=True, exist_ok=True)
        trades.to_csv(d / "trades.csv", index=False)
        daily.to_csv(d / "daily_summary.csv", index=False)
        r = daily_portfolio_returns(trades) if len(trades) else pd.Series(dtype=float)
        stats = performance_stats(r) if len(r) else {"n_days": 0}
        if len(r):
            stats["nw_t"] = newey_west_t(r)["t"]
            ci = bootstrap_ci(r, block=5)
            stats["boot_ci_lo"], stats["boot_ci_hi"] = ci["lo"], ci["hi"]
            if len(trades):
                cost_scenario(trades).to_csv(d / "cost_scenario.csv")
        if len(trades):
            stats["n_trades"] = int((trades["status"] == "FILLED").sum())
            stats["n_skipped_limit_up"] = int((trades["status"] == "SKIP_LIMIT_UP").sum())
            stats["n_deferred"] = int((trades["status"] == "DEFERRED").sum())
        stats["group"] = sc.group
        stats["signal"] = sc.signal
        stats["top_n"] = sc.top_n
        stats["exit_rule"] = sc.exit_rule
        stats["drop_unknown_st"] = sc.drop_unknown_st
        stats["neutral"] = sc.neutral
        stats["cash_constrained"] = sc.cash_constrained
        summary[sc.name] = stats

    df = pd.DataFrame(summary).T
    df.to_csv(out / "summary.csv")
    print(df.round(5).to_string())
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
