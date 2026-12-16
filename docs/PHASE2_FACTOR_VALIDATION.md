# Phase 2 因子检验框架（IC / 分层 / 相关性 / 统计检验）

> 状态：代码完成，**尚未在真实数据上运行**（当前机器无行情数据）。合成数据测试只验证公式。

## 1. 检验面板的构造（`analysis/panel.py`）

对每个交易日 T（需要 T−1 与 T+1 的日线）：

1. 1 分钟数据 → 尾盘切片（14:20–15:00）→ 因子（截止 cutoff，如 14:30）。
2. 可交易池：剔北交所 / ST / 停牌填充 / 日线缺失（`universe.build_tradable_pool`）。
3. 前向收益与策略口径一致（**毛收益、未扣成本**）：

   fwd_ret = T+1 开盘价 ÷ 信号时点下一根 bar 收盘价 − 1

   即 "14:30 看到因子 → 14:31 买入 → T+1 开盘卖出"。

输出长表：`trade_date, security_id, board, tradable, is_st, st_known, 9 个因子, fwd_ret`。

## 2. 检验指标（`analysis/validation.py`）

| 指标 | 定义 | 判读 |
|---|---|---|
| 日度 IC | 当日横截面 Spearman 秩相关（因子 vs fwd_ret） | 自实现秩相关，不依赖 scipy |
| IC 均值 | 日度 IC 的时间序列均值 | 方向与强度 |
| IC_IR | IC 均值 / IC 标准差 | 稳定性 |
| IC t | IC_IR × √n_days | \|t\| > 2 视为显著（还需多重检验校正） |
| IC 胜率 | IC > 0 的天数占比 | — |
| 分层收益 | 按因子当日排序等分 5 层，各层 fwd_ret 逐日均值 | 单调性 = 因子有效 |
| 因子相关矩阵 | 横截面秩相关（pooled） | 高相关（>0.7）因子需合并/取舍 |

## 3. 统计检验（`analysis/stats.py`）

- `bootstrap_ci(values, block=5)`：循环块状 bootstrap，保留序列自相关，给均值 95% 置信区间；
- `welch_t(a, b)`：两组独立样本 Welch t；
- `newey_west_t(values)`：对序列相关/异方差稳健的均值 t 统计量（默认 lag = ⌊4(n/100)^(2/9)⌋）。

## 4. 绩效指标（`backtest/metrics.py`）

`performance_stats(daily_returns)`：总收益、年化收益（242 日/年）、年化波动、夏普（rf=0）、最大回撤、卡玛、日胜率；
`daily_portfolio_returns(trades)`：把逐笔成交表汇总为逐日等权组合收益；
`equity_curve` / `max_drawdown`。

## 5. 运行方式

```powershell
.\\.venv\\Scripts\\python.exe scripts\\run_factor_validation.py --start 20240101 --end 20241231 --cutoff 14:30
```
输出到 `outputs/validation/cutoff_1430_<start>_<end>/`：`panel.parquet`、`ic_daily.csv`、`ic_summary.csv`、`quantile_returns.csv`、`factor_corr.csv`。

回测侧 `scripts/run_phase1_backtest.py` 现在会额外输出 `metrics.json`（含 NW t 与块状 bootstrap 置信区间）。

## 6. 验收判据（Phase 2，建议；需在真实数据上执行后确认）

1. 至少 2 个因子 \|IC 均值\| ≥ 0.02 且 \|IC t\| ≥ 2；
2. 分层收益近单调（Q5−Q1 方向一致），且 Q5−Q1 的 bootstrap 95% 区间不跨 0；
3. 因子相关性矩阵无 \|ρ\| > 0.8 的冗余对；
4. 分年（至少 3 个年份）方向一致，不得只有某一年显著；
5. 「含/不含未知 ST」双池 IC 方向一致（ST 敏感性 A/B）。

> 以上判据为默认建议，最终确认以用户/交付包为准。