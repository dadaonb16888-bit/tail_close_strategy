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
from tail_close.audit.manifest import write_manifest  # noqa: E402
from tail_close.config import cost_model_from_config, data_root, load_config, scope_from_config  # noqa: E402
from tail_close.backtest.ledger import PortfolioLedger, daily_summary_from_trades  # noqa: E402
from tail_close.backtest.metrics import daily_portfolio_returns, performance_stats  # noqa: E402
from tail_close.backtest.pipeline import (  # noqa: E402
    _adj_series,
    _cutoff_price,
    _daily_panel,
    _exit_prices_and_blocked,
    _limit_table_for,
    _load_minute_day,
    _mktcap_table_for,
    _minute_standardize,
    _pool_minute_frame,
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
from tail_close.providers.offline_jinyue import OfflineDataset  # noqa: E402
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
    drop_unknown_st: bool = True
    neutral: bool = False
    cash_constrained: bool = False
    capital: float = 1_000_000.0
    group: str = ""


def build_scenarios(only_compare: bool = False, signal_set: str = "momentum", strict_unknown_st: bool = True) -> list[Scenario]:
    sc: list[Scenario] = []
    names = ("R1", "R2", "R3") if signal_set == "reversal" else ("S1", "S2", "S3")
    # 1) 三信号对比
    for s in names:
        sc.append(Scenario(f"cmp_{s}_top50_open", s, 50, "next_open", drop_unknown_st=strict_unknown_st, group="compare"))
    if only_compare:
        return sc
    # 2) 参数敏感性：S1 top_n × exit
    for n in (20, 30, 50, 80, 100):
        for ex in ("next_open", "next_close"):
            sc.append(Scenario(f"sens_S1_top{n}_{ex}", "S1", n, ex, drop_unknown_st=strict_unknown_st, group="sensitivity"))
    # 3) 未知 ST 双池 A/B（keep 即 cmp_S1；drop 单独）
    sc.append(Scenario("st_ab_keep_unknown", "S1", 50, "next_open", drop_unknown_st=False, group="st_ab"))
    sc.append(Scenario("st_ab_drop_unknown", "S1", 50, "next_open", drop_unknown_st=True, group="st_ab"))
    # 4) 板块×流通市值中性化
    sc.append(Scenario("neutral_S1_top50_open", "S1", 50, "next_open", drop_unknown_st=strict_unknown_st, neutral=True, group="neutral"))
    # 5) 单一现金账户约束
    sc.append(Scenario("cash_S1_top50_open", "S1", 50, "next_open", drop_unknown_st=strict_unknown_st, cash_constrained=True, group="cash"))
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
    return entry_price, blocked, (entry_rows["volume"].astype(float) if "volume" in entry_rows.columns else None)


def main() -> int:
    ap = argparse.ArgumentParser(description="Phase 5 批量回测套件")
    ap.add_argument("--config", default=None, help="配置文件路径（默认 config/data.yaml 或 example）")
    ap.add_argument("--root", default=None)
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--out", default=str(ROOT / "outputs" / "phase5"))
    ap.add_argument("--only-compare", action="store_true", help="只跑三信号对比（用于多年份/样本外验收）")
    ap.add_argument("--signal-set", choices=["momentum", "reversal"], default="momentum",
                    help="momentum=S1/S2/S3；reversal=R1/R2/R3（仅配合 --only-compare 生效）")
    args = ap.parse_args()

    cfg = load_config(args.config)
    root = args.root or str(data_root(cfg))
    scope = scope_from_config(cfg)
    cost = cost_model_from_config(cfg)
    ds = OfflineDataset(root=root, exclude_bse=scope["exclude_bse"])
    if not ds.available():
        print(f"[FAIL] 数据根目录不可用：{root}")
        return 2

    st_dir = ROOT / "data" / "metadata" / "st_table"
    limit_dir = st_dir.parent / "limit_price"
    mktcap_dir = st_dir.parent / "mktcap"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    scenarios = build_scenarios(only_compare=args.only_compare, signal_set=args.signal_set, strict_unknown_st=scope["drop_unknown_st"])
    state = {}
    for sc in scenarios:
        spec = replace(SIGNALS[sc.signal], top_n=sc.top_n)
        state[sc.name] = {
            "sc": sc,
            "spec": spec,
            "ledger": PortfolioLedger(cost, initial_cash=sc.capital if sc.cash_constrained else None),
        }

    days = [d for d in ds.daily_days() if args.start <= d <= args.end]
    limit_cache: dict = {}
    mktcap_cache: dict = {}
    cutoffs = sorted({state[n]["spec"].cutoff_str for n in state})
    t0 = pd.Timestamp.now()

    for i in range(1, len(days) - 1):
        day = days[i]
        prev_day = days[i - 1]
        minute_day = _minute_standardize(_load_minute_day(ds, day, int(day[:4])))
        daily_day = _daily_panel(ds.load_daily_day(day))
        daily_prev = _daily_panel(ds.load_daily_day(prev_day))
        limit_table = _limit_table_for(limit_dir, day[:4], limit_cache)
        up_day, down_day = limit_series(limit_table, day, daily_day.index)
        exits = {
            "next_open": _exit_prices_and_blocked(daily_day, "open", day, down_day),
            "next_close": _exit_prices_and_blocked(daily_day, "close", day, down_day),
        }
        tail = extract_tail_slice(minute_day)

        adj_day = _adj_series(daily_day)
        # next_open 在开盘卖出（早于尾盘入场），先释放现金；
        # next_close 的卖出发生在 15:00，必须在 14:31 买入尝试之后执行。
        for st in state.values():
            if st["sc"].exit_rule != "next_close":
                ep, eb = exits[st["sc"].exit_rule]
                st["ledger"].try_close(day, ep, eb, exit_adj=adj_day)

        if not tail.empty:
            # 每个 cutoff 用各自截止时点可见的累计成交量重建股票池，避免盘中偷看未来量
            pool_minute = _pool_minute_frame(ds, minute_day, day, int(day[:4]), cutoffs[-1])
            pools = {
                c: build_tradable_pool(
                    pool_minute, daily_day.reset_index(), st_dir, day,
                    exclude_st=True, drop_unknown_st=False, cutoff=c,
                ).set_index("security_id")
                for c in cutoffs
            }
            prev_daily_vol = daily_prev[["volume", "amount"]].copy()
            factors = {
                c: compute_tail_factors(tail, c, prev_daily=prev_daily_vol)
                for c in cutoffs
            }
            cutoff_px = {c: _cutoff_price(tail, c) for c in cutoffs}
            entry_info = {}
            for c in cutoffs:
                spec_c = next(s for s in (S1, S2, S3, R1, R2, R3) if s.cutoff_str == c)
                entry_info[c] = _entry_blocked(tail, _entry_label(spec_c), up_day, daily_day, day)
            mktcap_tab = _mktcap_table_for(mktcap_dir, day[:4], mktcap_cache)

            for st in state.values():
                sc, spec, ledger = st["sc"], st["spec"], st["ledger"]
                fac = factors[spec.cutoff_str]
                if fac.empty:
                    continue
                pool = pools[spec.cutoff_str]
                eligible = pool["tradable"] & pool["st_known"] if sc.drop_unknown_st else pool["tradable"]
                ctx = None
                if sc.neutral:
                    ctx = pd.DataFrame({"board": pool["board"]})
                    if mktcap_tab is not None:
                        ctx["float_mv"] = float_mv_series(
                            mktcap_tab, day, cutoff_px[spec.cutoff_str].reindex(ctx.index), ctx.index
                        )
                score = composite_score(fac, spec, context=ctx)
                sel = select_top(score, spec.top_n, eligible=eligible)
                selected = sel.index[sel == 1].tolist()
                if not selected:
                    continue
                entry_price, entry_blocked, entry_volume = entry_info[spec.cutoff_str]
                if sc.cash_constrained:
                    budget = max(ledger.cash, 0.0) / len(selected)
                else:
                    budget = sc.capital / len(selected)
                ledger.open_positions(
                    day, selected, entry_price, entry_blocked, budget,
                    entry_volume=entry_volume, entry_adj=adj_day,
                )

        for st in state.values():
            if st["sc"].exit_rule == "next_close":
                ep, eb = exits[st["sc"].exit_rule]
                st["ledger"].try_close(day, ep, eb, exit_adj=adj_day)
            st["ledger"].record_nav(day, daily_day["close"] if "close" in daily_day.columns else None)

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
            st["ledger"].try_close(last_day, ep, eb, exit_adj=_adj_series(daily_last))
            st["ledger"].record_nav(last_day, daily_last["close"] if "close" in daily_last.columns else None)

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
        nav = ledger.nav_frame()
        if len(nav):
            nav.to_csv(d / "nav.csv", index=False)
        # 逐笔等权收益（归因用）与账户净值收益（组合决策用）分列报告
        r = daily_portfolio_returns(trades.drop(columns=["account_return"], errors="ignore")) if len(trades) else pd.Series(dtype=float)
        stats = performance_stats(r) if len(r) else {"n_days": 0}
        if len(nav) > 1:
            from tail_close.backtest.metrics import nav_daily_returns
            acct_r = nav_daily_returns(nav)
            ast = performance_stats(acct_r)
            stats["account_total_return"] = ast.get("total_return")
            stats["account_annualized_return"] = ast.get("annualized_return")
            stats["account_max_drawdown"] = ast.get("max_drawdown")
            stats["account_avg_daily"] = ast.get("avg_daily")
            stats["account_nw_t"] = newey_west_t(acct_r)["t"] if len(acct_r) > 2 else float("nan")
        if len(r):
            stats["nw_t"] = newey_west_t(r)["t"]
            ci = bootstrap_ci(r, block=5)
            stats["boot_ci_lo"], stats["boot_ci_hi"] = ci["lo"], ci["hi"]
            if len(trades):
                cost_scenario(trades).to_csv(d / "cost_scenario.csv")
        if len(trades):
            stats["n_trades"] = int((trades["status"] == "FILLED").sum())
            stats["n_skipped_limit_up"] = int((trades["status"] == "SKIP_LIMIT_UP").sum())
            stats["n_skipped_no_volume"] = int((trades["status"] == "SKIP_NO_VOLUME").sum())
            stats["n_skipped_liquidity"] = int((trades["status"] == "SKIP_LIQUIDITY").sum())
            stats["n_deferred"] = int((trades["status"] == "DEFERRED").sum())
            stats["n_deferred_adj_invalid"] = int((trades["status"] == "DEFERRED_ADJ_INVALID").sum())
            stats["n_adj_anomalies"] = len(ledger.adj_anomalies)
            stats["n_partial_fill"] = int(trades["partial_fill"].fillna(False).astype(bool).sum()) if "partial_fill" in trades else 0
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
    write_manifest(out, dataset=ds, cfg=cfg, extra={"args": vars(args)})
    print(df.round(5).to_string())
    print(f"输出 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
