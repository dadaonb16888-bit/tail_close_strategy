# 第三轮整改开发说明（2026-12-25）

基线 GitHub main 8ba69f9fd2f8716732ba7ab03605be440baaa2e8。

## 本轮代码

- D01：三个生产入口统一使用对应退出时点成交量（09:30 合并 bar 或 15:00 bar），缺失、零量、容量不足顺延，部分退出只释放实际卖出净额，剩余头寸继续持有。完整退出后 FILLED 汇总全部分批卖出金额与费用；PARTIAL_EXIT 是现金事件，不能再计入逐笔收益。OPEN_AT_END 记录剩余股数。
- D02：缺价沿用最近有效估值、日期，并记录 stale 状态。拆股调整股数的同时调整历史估值价格。权益含现金及持仓市值，买入费用与滑点立即反映在权益。
- D03：复权因子异常时隔离交易和估值，NAV 为 NaN，记录受影响证券。后续有效因子可恢复计算；不回填历史日期。整个期间账户指标 unavailable，避免跨缺口计算虚假累计收益。
- E05：基线比较新增 --cash-constrained，输出每个组合独立现金账户 NAV 和账户指标状态。既有逐笔归因继续单列。
- 对旧测试中缺失最后一日分钟行情的 fixture 补足该日合成 bar；费用测试改为检查实际市值公式。

## 验证

运行 python -m pytest -q -rs。134 passed, 9 skipped（缺少真实数据）, 6 warnings。上轮专项脚本 13/13 通过。新增 14 项独立测试，包括双退出时点零量和缺失最后交易日、容量不足、分批卖出、缺价、延迟复权。没有独立验证真实数据。

## 执行与估值限制

1. 09:30 合并 bar 成交量仅为容量代理，日线开盘价仍是模拟执行价格，不声称真实竞价可成交；15:00 bar 同理。未使用全日成交量来决定开盘退出。需要更精细的竞价成交数据才能进一步验证。直接调用账本不传 exit_volume 保留旧接口，标记 legacy_unverified，不用于三个生产入口。max_participation 默认 10%，部分卖出以 100 股取整，全部退出允许余股。
2. 分批卖出最终收益采用累计卖出净额，费用按每次成交结算。复权因子模拟股数的既有假设仍保留，非真实分红现金与送转明细。
3. stale 是陈旧估值，账户指标另报 stale 天数，不可视作实时可交易估值。invalid 日不补零、不回填，后续必须用真实公司行为数据独立对账。
4. 既有研究输出是旧口径历史快照，本轮未覆盖。严格 ST 池覆盖仍不足，未取得本地真实行情，不能证明策略收益。

## 下一次运行

在具备历史数据和元数据的环境，先执行全量测试，再分别执行：

    python scripts/run_phase1_backtest.py --start 20240101 --end 20241231 --signal S1 --top-n 50 --cash-constrained
    python scripts/run_baseline_compare.py --start 20240101 --end 20241231 --top-ns 50 --cash-constrained --out outputs/review3_account

根据实际数据配置补充 --config/--root。检查 trades.csv 的 DEFERRED / PARTIAL_EXIT / OPEN_AT_END、exit_evidence、exit_observed_volume；检查 nav.csv 中 cash + market_value == equity（有效估值日），以及 valuation_status。统计触发次数、标记未平仓和缺价风险。通过真实数据验证前维持研究状态。补历史 ST、逐日配对对照与成本敏感性后再决定继续研究的策略。
