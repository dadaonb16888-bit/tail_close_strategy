"""E05：预登记简单组合对比（真实数据，Top5/10/20/50）。

一次读取每日分钟/日线，同时评估 `analysis.baselines.PORTFOLIOS` 中全部组合：
- random_pool、simple_momentum、low_volatility、vwap_pullback、volume_price、s1_legacy、r1_legacy；
- 每个组合 × top_n 5/10/20/50 使用独立 PortfolioLedger，执行与 Phase 1/复审修复后同口径：
  T 日 cutoff 打分 → T+1 分钟 bar 入场价、零量/涨停拒单、T+1 开盘卖出、跌停/停牌顺延、含公司行为复利。

用法：
    .venv\\Scripts\\python.exe scripts\\run_baseline_compare.py --start 20240101 --end 20241231 --out outputs\\e05_baselines
"""
from __future__ import annotations

import argparse
import sys
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from tail_close.analysis.baselines import PORTFOLIOS, score_portfolio  # noqa: E402
from tail_close.analysis.robustness import cost_scenario  # noqa: E402
from tail_close.analysis.stats import bootstrap_ci, newey_west_t  # noqa: E402
from tail_close.audit.manifest import write_manifest  # noqa: E402
from tail_close.backtest.ledger import PortfolioLedger, daily_summary_from_trades  # noqa: E402
from tail_close.backtest.metrics import account_metrics, daily_portfolio_returns, performance_stats  # noqa: E402
from tail_close.backtest.pipeline import (  # noqa: E402
    _adj_series,
    _daily_panel,
    _exit_prices_and_blocked,
    _exit_volumes,
    _limit_table_for,
    _load_minute_day,
    _minute_standardize,
    _pool_minute_frame,
    _pre_close,
    _round_limit,
    limit_rate,
)
from tail_close.config import cost_model_from_config, data_root, load_config, scope_from_config  # noqa: E402
from tail_close.data.limits import limit_series  # noqa: E402
from tail_close.data.sessions import board_of  # noqa: E402
from tail_close.data.tail_slice import extract_tail_slice  # noqa: E402
from tail_close.data.universe import build_tradable_pool  # noqa: E402
from tail_close.factors.asof_factors import compute_asof_factors  # noqa: E402
from tail_close.factors.tail_factors import compute_tail_factors  # noqa: E402
from tail_close.providers.offline_jinyue import OfflineDataset  # noqa: E402
from tail_close.signals.definitions import select_top  # noqa: E402


def _entry_label(cutoff: str) -> str:
    t = datetime.strptime(cutoff, "%H:%M") + timedelta(minutes=1)
    return t.strftime("%H:%M")


def _entry_info(tail: pd.DataFrame, entry_label: str, up_day: pd.Series, daily_day: pd.DataFrame, day: str):
    rows = tail[tail["timestamp"].dt.strftime("%H:%M") == entry_label].set_index("security_id")
    price = rows["close"].astype(float)
    volume = rows["volume"].astype(float) if "volume" in rows.columns else None
    blocked = pd.Series(False, index=price.index)
    for sid in price.index:
        up = up_day.get(sid, float("nan"))
        if pd.isna(up) or float(up) <= 0:
            pre = _pre_close(daily_day, sid)
            if pd.notna(pre) and pre > 0:
                up = _round_limit(pre, limit_rate(board_of(sid), day))
        if pd.notna(up) and float(up) > 0:
            blocked.loc[sid] = float(price.loc[sid]) >= float(up) - 1e-6
    return price, blocked, volume


def main() -> int:
    ap = argparse.ArgumentParser(description="E05 预登记简单组合对比")
    ap.add_argument("--config", default=None)
    ap.add_argument("--root", default=None)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--cutoff", default="14:30")
    ap.add_argument("--top-ns", default="5,10,20,50")
    ap.add_argument("--cash-constrained", action="store_true", help="每个组合使用独立现金账户")
    ap.add_argument("--capital", type=float, default=1_000_000.0)
    ap.add_argument("--drop-unknown-st", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "outputs" / "e05_baselines"))
    args = ap.parse_args()

    top_ns = [int(x) for x in args.top_ns.split(",") if x.strip()]
    cfg = load_config(args.config)
    root = args.root or str(data_root(cfg))
    scope = scope_from_config(cfg)
    cost = cost_model_from_config(cfg)
    ds = OfflineDataset(root=root, exclude_bse=scope["exclude_bse"])
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{root}")
        return 2
    drop_unknown = bool(args.drop_unknown_st or scope["drop_unknown_st"])
    st_dir = ROOT / "data" / "metadata" / "st_table"
    limit_dir = st_dir.parent / "limit_price"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    state = {}
    for p in PORTFOLIOS:
        for n in top_ns:
            name = f"{p.name}_top{n}"
            state[name] = {
                "portfolio": p.name,
                "top_n": n,
                "ledger": PortfolioLedger(cost, initial_cash=args.capital if args.cash_constrained else None),
            }

    days = [d for d in ds.daily_days() if args.start <= d <= args.end]
    limit_cache: dict = {}
    vol_history: deque = deque(maxlen=20)
    entry_label = _entry_label(args.cutoff)
    t0 = pd.Timestamp.now()

    for i in range(1, len(days) - 1):
        day, prev_day = days[i], days[i - 1]
        minute_day = _minute_standardize(_load_minute_day(ds, day, int(day[:4])))
        daily_day = _daily_panel(ds.load_daily_day(day))
        daily_prev = _daily_panel(ds.load_daily_day(prev_day))
        if "volume" in daily_prev.columns:
            vol_history.append(pd.to_numeric(daily_prev["volume"], errors="coerce").astype(float))
        limit_table = _limit_table_for(limit_dir, day[:4], limit_cache)
        up_day, down_day = limit_series(limit_table, day, daily_day.index)
        exit_price, exit_blocked = _exit_prices_and_blocked(daily_day, "open", day, down_day)
        exit_volume = _exit_volumes(ds, day, "open", minute_day)
        adj_day = _adj_series(daily_day)
        for st in state.values():
            st["ledger"].try_close(day, exit_price, exit_blocked, exit_adj=adj_day, exit_volume=exit_volume)

        tail = extract_tail_slice(minute_day)
        if tail.empty:
            for st in state.values():
                st["ledger"].record_nav(day, daily_day["close"] if "close" in daily_day.columns else None)
            continue

        prefix = _pool_minute_frame(ds, minute_day, day, int(day[:4]), args.cutoff)
        pool = build_tradable_pool(
            prefix, daily_day.reset_index(), st_dir, day,
            exclude_st=scope["exclude_st"], drop_unknown_st=drop_unknown, cutoff=args.cutoff,
        ).set_index("security_id")
        eligible = pool["tradable"].astype(bool)
        prev_daily_vol = daily_prev[["volume", "amount"]].copy()
        legacy = compute_tail_factors(tail, args.cutoff, prev_daily=prev_daily_vol)
        if vol_history:
            avg20 = pd.concat(list(vol_history), axis=1).mean(axis=1)
            prev_asof = pd.DataFrame({"avg_volume_20": avg20})
        else:
            prev_asof = None
        asof = compute_asof_factors(prefix, args.cutoff, prev_daily=prev_asof)
        entry_price, entry_blocked, entry_volume = _entry_info(tail, entry_label, up_day, daily_day, day)

        scores = {}
        for p in PORTFOLIOS:
            scores[p.name] = score_portfolio(p.name, asof, legacy, eligible, day)

        for key, st in state.items():
            score = scores[st["portfolio"]]
            sel = select_top(score, st["top_n"])
            selected = sel.index[sel == 1].tolist()
            if not selected:
                continue
            budget = (max(st["ledger"].cash, 0.) if args.cash_constrained else args.capital) / len(selected)
            st["ledger"].open_positions(
                day, selected, entry_price, entry_blocked, budget,
                entry_volume=entry_volume, entry_adj=adj_day,
            )
        for st in state.values():
            st["ledger"].record_nav(day, daily_day["close"] if "close" in daily_day.columns else None)

        if (i % 20 == 0) or i == len(days) - 2:
            print(f"[{pd.Timestamp.now()-t0}] day {i}/{len(days)-2} {day}", flush=True)

    if len(days) >= 3:
        last_day = days[-1]
        daily_last = _daily_panel(ds.load_daily_day(last_day))
        limit_last = _limit_table_for(limit_dir, last_day[:4], limit_cache)
        _, down_last = limit_series(limit_last, last_day, daily_last.index)
        exit_price, exit_blocked = _exit_prices_and_blocked(daily_last, "open", last_day, down_last)
        exit_volume = _exit_volumes(ds, last_day, "open")
        for st in state.values():
            st["ledger"].try_close(last_day, exit_price, exit_blocked, exit_adj=_adj_series(daily_last), exit_volume=exit_volume)
            st["ledger"].record_nav(last_day, daily_last["close"] if "close" in daily_last else None)

    summary = {}
    for key, st in state.items():
        ledger = st["ledger"]
        ledger.mark_open_at_end()
        trades = ledger.to_frame()
        d = out / key
        d.mkdir(parents=True, exist_ok=True)
        trades.to_csv(d / "trades.csv", index=False)
        daily = daily_summary_from_trades(trades)
        daily.to_csv(d / "daily_summary.csv", index=False)
        r = daily_portfolio_returns(trades.drop(columns=["account_return"], errors="ignore")) if len(trades) else pd.Series(dtype=float)
        stats = performance_stats(r) if len(r) else {"n_days": 0}
        nav = ledger.nav_frame()
        if len(nav):
            nav.to_csv(d / "nav.csv", index=False)
            stats.update(account_metrics(nav))
        stats["cash_constrained"] = args.cash_constrained
        if len(r):
            stats["nw_t"] = newey_west_t(r)["t"]
            ci = bootstrap_ci(r, block=5)
            stats["boot_ci_lo"], stats["boot_ci_hi"] = ci["lo"], ci["hi"]
        if len(trades):
            stats["n_trades"] = int((trades["status"] == "FILLED").sum())
            stats["n_skipped_limit_up"] = int((trades["status"] == "SKIP_LIMIT_UP").sum())
            stats["n_skipped_no_volume"] = int((trades["status"] == "SKIP_NO_VOLUME").sum())
            stats["n_skipped_liquidity"] = int((trades["status"] == "SKIP_LIQUIDITY").sum())
            stats["n_deferred"] = int((trades["status"] == "DEFERRED").sum())
            stats["n_deferred_adj_invalid"] = int((trades["status"] == "DEFERRED_ADJ_INVALID").sum())
            stats["n_adj_anomalies"] = len(st["ledger"].adj_anomalies)
            stats["n_partial_fill"] = int(trades["partial_fill"].fillna(False).astype(bool).sum()) if "partial_fill" in trades else 0
            cost_scenario(trades).to_csv(d / "cost_scenario.csv")
        stats["portfolio"] = st["portfolio"]
        stats["top_n"] = st["top_n"]
        stats["cutoff"] = args.cutoff
        stats["exit_rule"] = "next_open"
        stats["drop_unknown_st"] = drop_unknown
        summary[key] = stats

    df = pd.DataFrame(summary).T
    df.to_csv(out / "summary.csv")
    write_manifest(out, dataset=ds, cfg=cfg, extra={"args": vars(args)})
    cols = [c for c in ["n_days", "avg_daily", "daily_vol", "annualized_return", "max_drawdown", "nw_t", "n_trades"] if c in df.columns]
    print(df[cols].round(5).to_string() if cols else df.to_string())
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
