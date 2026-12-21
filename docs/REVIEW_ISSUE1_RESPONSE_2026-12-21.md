# GitHub Issue #1 复审修复与验收（2026-12-21）

对应 Issue：`dadaonb16888-bit/tail_close_strategy#1`（基线提交 `d6d9bfae64abe6f08c9d1b60ed064b83b227dbb4`）。
本轮只修复代码正确性与验收测试，不改变研究结论；修复后严格池 2024 S1 Top50 与随机对照已按固定输入/费用/配置重跑。

## 一、逐项修复

| 编号 | 问题 | 修复要点 | 相关文件 |
|---|---|---|---|
| P0-01 | 截止后成交量改变股票池 | `suspension_flags` 只统计 `<= cutoff` 的累计成交量，新增 `volume_asof` / `volume_window_complete`；`build_tradable_pool` 删除“日线最终成交量解锁停牌”分支。早盘窗口缺失显式标记 `volume_window_complete=False`，零量按停牌保守处理；回测/面板/基线脚本在只加载尾盘切片时改为加载 `09:30..cutoff` 前缀数据。 | `src/tail_close/data/universe.py`, `src/tail_close/backtest/pipeline.py`, `src/tail_close/analysis/panel.py`, `src/tail_close/analysis/decomposition.py`, `scripts/run_baseline_compare.py`, `scripts/run_batch_suite.py` |
| P0-02 | 单边缺失复权因子造成虚假盈亏 | 新增公司行为统一模块 `corporate_actions.py`，面板与账本共用同一套有效性判断（非空、有限且 >0）。账本入场因子缺失/非正 → `SKIP_ADJ_INVALID` 隔离不开仓；退出因子缺失/非正 → `DEFERRED_ADJ_INVALID` 顺延并写入 `ledger.adj_anomalies`，绝不静默补 1。面板逐行输出 `adj_valid` / `adj_status`，无效时 `fwd_ret` 与分段收益为 NaN。仅调用方两端完全未提供复权数据时保留 `not_provided` 旧接口口径。 | `src/tail_close/data/corporate_actions.py`, `src/tail_close/backtest/ledger.py`, `src/tail_close/analysis/panel.py`, `src/tail_close/analysis/decomposition.py` |
| P0-03 | 顺延持仓盯市与卖出结算口径不同 | 复权因子变化通过调整持仓股数实现：`shares *= adj_now / last_adj`；跌停/停牌顺延日也先同步股数，再盯市；卖出按调整后股数结算。缺价时用经济等价入场价（考虑复权比例），拆股样例（10→5、因子 1→2）顺延日净值保持 10000，次日同价卖出仍为 10000，最大回撤 0。 | `src/tail_close/backtest/ledger.py` |
| P1-04 | 成交量只检查是否为正 | 数据口径确认 `volume` 单位=股（`config/data.yaml` `volume_unit: share`、`docs/DATA_AUDIT.md`）。`PortfolioLedger` 增加 `max_participation`（默认 0.10，可通过 `BacktestConfig.max_participation` 配置），买入股数上限=`floor(入场分钟成交量 × 参与率)` 向下取整到手；不足 1 手记 `SKIP_LIQUIDITY`，超过容量记部分成交（`requested_shares`/`filled_shares`/`available_volume`/`partial_fill`）。 | `src/tail_close/backtest/ledger.py`, `src/tail_close/backtest/engine.py`, `src/tail_close/backtest/pipeline.py` |
| P1-05 | 公共函数把累计收益当逐日收益 | `daily_portfolio_returns` 遇到非空 `account_return` 直接抛出 `ValueError`，不再按开仓日取累计值；新增 `nav_daily_returns(nav)` 从完整 NAV 序列取 `daily_return`（包含无交易日与顺延盯市日）。逐笔归因需显式删除 `account_return` 列。 | `src/tail_close/backtest/metrics.py` |
| P1-06 | 严格 ST 池覆盖分层披露 | 新增 `strict_pool_coverage_by_year_board(panel)`，逐年 × 交易板块输出原始数/已知 ST 数/已知 ST 剔除/ST 未知剔除/其他排除/最终可选数/明确分母/占比；新增 CLI `scripts/report_pool_coverage.py`，结果写入 `outputs/pool_coverage/strict_pool_coverage.csv`。 | `src/tail_close/data/universe.py`, `scripts/report_pool_coverage.py` |
| P2-07 | 全样本分位数仅适用于描述性分析 | `breadth_state_daily` 新增 `mode="causal"` + `min_history`：阈值只用截至前一日的历史扩展窗口，历史不足显式标记，追加未来日期不改变历史状态；默认 `descriptive` 仍明确标注为样本内描述性分层。`breadth_state_summary` 改为完整交易日序列上的联合分组 OLS + Newey-West HAC 对比（`mean_state − mean_benchmark`，基准均值含全部交易日权重），bootstrap 按完整交易日顺序做配对块状重采样。 | `src/tail_close/analysis/market_breadth.py` |

## 二、新增验收/回归测试

`tests/test_issue1_regressions.py`（13 项）：

- P0-01：截止 14:30 累计量为 0 时，14:31 成交量或日线最终成交量变化不再改变 `suspended/tradable`；含早盘前缀数据可正常交易；仅尾盘切片显式标记 `volume_window_complete=False`。
- P0-02：入场因子缺失/非正隔离 `SKIP_ADJ_INVALID`；退出因子缺失/非正 `DEFERRED_ADJ_INVALID` + `adj_anomalies`；双边缺失、非正值面板 `adj_valid=False`、`fwd_ret=NaN`；双边有效时面板 `fwd_ret` 与公式一致。
- P0-03：拆股 10→5、因子 1→2，顺延日股数 100→200、盯市净值 10000；次日同价卖出现金 10000；完整 NAV 最大回撤 0、逐笔净收益 0。
- P1-04：100 股容量×10% 不足一手 → `SKIP_LIQUIDITY`；5000 股×10%=500 股容量，申请 10000 股 → 部分成交 500 股；100% 参与率下成交不超过容量。
- P1-05：累计 `account_return` 连续 10% 被拒绝；完整 NAV 含无交易日与延迟退出日；逐笔归因仅在显式删除累计列后按开仓日计算。
- P1-06：核对逐年 × 板块的 `raw = st_excluded + unknown_st_rows + other_excluded + final_tradable` 与分母/占比。
- P2-07：追加未来极端日期后历史 causal 状态完全不变；`mean_benchmark` 等于完整交易日全样本均值，`nw_t_excess` 与完整序列联合 HAC 一致；间隔不均的稀疏状态日期仍按完整时间轴估计。

全量测试：**129 passed**（原有 116 项 + 新增 13 项，耗时 117.36s；命令：`.\\.venv\\Scripts\\python.exe -m pytest -q --basetemp "D:\\股票策略\\tail_close_strategy\\.pytest_tmp"`）。

## 三、严格池 2024 S1 Top50 修复前后对比

固定配置：`start=20240101, end=20241231, signal=S1, top_n=50, exit_rule=next_open, capital=1,000,000, drop_unknown_st=True（严格池）, cash_constrained=False`；费用沿用 `config/data.yaml` 统一费率；修复后新口径另加 `max_participation=0.10`。

| 指标 | 修复前（`strict_baseline_2024`） | 修复后（`strict_baseline_2024_post_review`） | 变化 |
|---|---:|---:|---:|
| 候选集合（trade_date, security_id） | 11,996 | 11,996 | 完全相同（交集 11,996，差集 0） |
| FILLED 成交笔数 | 11,568 | 11,288 | -280 |
| 逐笔日均净收益（按开仓日等权） | -0.7208% | **-0.9000%** | -0.1792pp |
| NW t | -8.63 | -10.91 | 更显著为负 |
| 逐笔等权日收益复利总收益 | -82.66% | -88.76% | -6.10pp |
| 逐笔等权日收益复利最大回撤 | -82.66% | -88.76% | -6.10pp |
| SKIP_LIMIT_UP | 288 | 288 | 0 |
| SKIP_NO_VOLUME | 138 | 138 | 0 |
| SKIP_LIQUIDITY（P1-04 新增） | — | 280 | 新增未成交拒单 |
| 部分成交 FILLED 笔数（P1-04） | — | 4,203 | 37.2% 成交为部分成交 |
| DEFERRED（跌停/停牌等价格原因） | 102 | 59 | -43 |
| DEFERRED_ADJ_INVALID（P0-02 复权因子缺失/非正） | — | 36（8 只股票） | 隔离顺延，不静默补 1 |
| SKIP_SIZE | 2 | 2 | 0 |

要点：
- **候选集合零差异**：P0-01 修复后 cutoff 前累计量严格只用 `<=14:30` 数据，候选与旧实现完全一致，证明没有因修复引入新的前视或错误剔除。
- **成交与收益口径变化**：P1-04 的 10% 参与率约束使 280 笔因容量不足 1 手被拒（`SKIP_LIQUIDITY`），4,203 笔部分成交（申请股数被压缩到容量内；最小 100 股、中位 1,900 股），叠加最低 5 元佣金后小额成交费用占比上升；同时 P0-02 对 36 条复权因子缺失/非正记录隔离顺延（8 只股票，集中在停牌/复牌日），导致 FILLED 由 11,568 降至 11,288、日均净收益由 -0.7208% 变为 -0.9000%。方向与显著性不变：仍为显著负收益，不改变“尾盘隔夜 long-only 不成立、不进入模拟盘”的结论。
- **口径说明**：本单基线固定配置 `cash_constrained=False`，每笔按 20,000 元独立定额，不产生账户级 NAV；表中的“复利总收益/最大回撤”是按开仓日统计的已平仓逐笔净收益等权日序列复利计算（归因口径），不是按交易日盯市的账户收益/账户最大回撤。若需账户口径，应另行启用 `--cash-constrained` 并以 `nav.csv` 的 `daily_return` 统计（本报告不将两种口径混用）。

## 四、随机对照（E05，Top50）修复后

固定配置：`start=20240101, end=20241231, cutoff=14:30, top_n=50, exit_rule=next_open, capital=1,000,000, drop_unknown_st=True, cash_constrained=False`；修复后 `max_participation=0.10`。

| 组合（Top50） | 修复前日均净收益（NW t） | 修复后日均净收益（NW t） | 修复前 FILLED | 修复后 FILLED | 修复后部分成交 | 修复后新增拒单/异常 |
|---|---:|---:|---:|---:|---:|---|
| random_pool | -0.3066%（-4.39） | **-0.4012%（-5.60）** | 11,704 | 11,461 | 4,724 | SKIP_LIQUIDITY 243；DEFERRED_ADJ_INVALID 179；OPEN_AT_END 1 |
| r1_legacy | -0.5985%（-5.21） | -0.6956%（-6.64） | 9,996 | 9,766 | — | — |
| s1_legacy | -0.7208%（-8.63） | -0.9000%（-10.91） | 11,568 | 11,288 | 4,203 | SKIP_LIQUIDITY 280；DEFERRED_ADJ_INVALID 36 |
| vwap_pullback | -0.4216%（-9.16） | -0.5288%（-11.54） | 9,604 | 9,389 | — | — |
| volume_price | -0.6707%（-7.49） | -0.7726%（-8.71） | 11,297 | 11,066 | — | — |
| simple_momentum | -0.9950%（-11.08） | -1.0614%（-11.82） | 11,386 | 11,277 | — | — |
| low_volatility | -2.7836%（-6.68） | -3.1464%（-6.42） | 3,669 | 3,392 | — | 大量涨停/流动性拒单 |

- 随机对照候选集合修复前后均为 12,000 个（交集 12,000，差集 0），与单基线一致，P0-01 修复未改变任何候选。
- 全部 7 个预登记组合在严格池 2024 仍为显著负净收益；最好 random_pool Top50 由 -0.3066%/日变为 -0.4012%/日，s1_legacy 重跑值（-0.9000%）与单独 `run_phase1_backtest.py` 基线完全一致，交叉验证通过。
- 修复后各组合 `summary.csv` 的 `max_drawdown` 是逐笔等权日净收益复利口径（random_pool -62.35%、s1_legacy -88.76%）；本 E05 配置 `cash_constrained=False`，无账户 NAV，故账户盯市最大回撤不在此表混报。所有结果仍不支持进入模拟盘。

> 修复后明细输出：`outputs/strict_e05_2024_post_review/summary.csv` 与各组合目录的 `trades.csv`/`daily_summary.csv`；单基线：`outputs/strict_baseline_2024_post_review/S1_20240101_20241231/metrics.json`。

## 五、严格 ST 池逐年 × 板块覆盖披露（P1-06）

数据源：`outputs/validation_strict_2024/cutoff_1430_20240101_20241231_asof/panel.parquet`（2024 严格池 as-of 因子面板，分母=`raw_rows`，即面板内沪深 4 板块记录数；北交所已在入口排除）。

| 年份 | 板块 | 原始数 raw | 已知 ST 数 | 已知 ST 剔除 | ST 未知剔除 | 其他排除 | 最终可选 | 可选占比 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 2024 | 主板沪 | 406,398 | 405,305 | 10,281 | 1,093 | 0 | 395,024 | 97.20% |
| 2024 | 主板深 | 358,700 | 356,932 | 13,543 | 1,768 | 0 | 343,389 | 95.73% |
| 2024 | 创业板 | 323,180 | 0 | 0 | 323,180 | 0 | 0 | 0.00% |
| 2024 | 科创板 | 137,545 | 0 | 0 | 137,545 | 0 | 0 | 0.00% |
| **合计** | **全部沪深** | **1,225,823** | **762,237** | **23,824** | **463,586** | **0** | **738,413** | **60.24%** |

说明：
- 创业板/科创板在 2025 年前无历史 `是否ST` 字段、且同为 20% 涨跌幅无法用涨停幅度推断，严格池中 `st_known=false` 全部剔除；表中 `unknown_st_rows` 即该比例的分母来源。
- 面板仅包含进入因子计算的尾盘有数据记录，因此“其他排除”（停牌/日线缺失等）为 0；`raw = st_excluded + unknown_st_rows + other_excluded + final_tradable` 严格对账。
- 2024 严格池主板沪/主板深/创业板/科创板原始占比约 33.2%/29.3%/26.4%/11.2%，创业板+科创板合计约 37.6% 因 ST 未知被剔除，严格池结论仅代表可确认非 ST 的主板样本，需与保留未知 ST 的旧口径分开解读；旧口径结论同样为负（见 `docs/STRICT_POOL_UPDATE_2026-12-21.md`）。

## 六、复现命令

```powershell
cd D:\股票策略\tail_close_strategy
.\\.venv\\Scripts\\python.exe -m pytest -q --basetemp "D:\\股票策略\\tail_close_strategy\\.pytest_tmp"
.\\.venv\\Scripts\\python.exe scripts\\run_phase1_backtest.py --start 20240101 --end 20241231 --signal S1 --top-n 50 --out outputs\\strict_baseline_2024_post_review
.\\.venv\\Scripts\\python.exe scripts\\run_baseline_compare.py --start 20240101 --end 20241231 --top-ns 50 --out outputs\\strict_e05_2024_post_review
.\\.venv\\Scripts\\python.exe scripts\\report_pool_coverage.py --panel outputs\\validation_strict_2024\\cutoff_1430_20240101_20241231_asof\\panel.parquet --out outputs\\pool_coverage
```

## 七、结论是否改变

- 修复后严格池 2024 S1 Top50 单基线日均净收益 **-0.9000%**（NW t -10.91，11,288 笔），仍显著为负；参与率约束与复权异常隔离使结果较修复前 -0.7208% 更差，但候选集合完全一致，未改变方向与结论。
- 随机对照（E05 Top50）修复后结果见上节；无论修复前后，严格池全部预登记简单组合均未达到扣费正收益门槛，尾盘隔夜 long-only 方向维持“不成立、不进入模拟盘”。
