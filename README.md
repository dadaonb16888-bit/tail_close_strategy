# tail_close_strategy

A 股尾盘买入策略研究系统。口径：**T 日尾盘信号 → T 日尾盘买入 → T+1 卖出**。

- Phase 0（数据权限与数据审计）：**已通过**，交付物见 `docs/DATA_AUDIT.md` 等。
- Phase 1（数据底座、因子与回测框架）：**真实数据验收通过**（2015/2020/2024 已跑；第二轮复审 13 项检查已全部修复并通过，2024 S1 修复后日均 -0.7628%）。
- Phase 2（因子检验）：**已完成六年真实数据检验**（2015/2020/2021/2022/2023/2024）：六年 IC 方向全负，volatility IC 六年均显著；但低波动多头端 2021–2024 日均毛收益仅 +0.08%～+0.11%，扣费后无法盈利；详见 `docs/PHASE2_FACTOR_VALIDATION.md` 与 `docs/PHASE1_ACCEPTANCE.md`。
- Phase 4（稳健性）：六年安慰剂 + BH-FDR 已完成，见 `docs/PHASE4_ROBUSTNESS.md`；S1 六年均显著差于随机，R1 仅在 2015/2020/2024 毛收益跑赢随机，2021–2024 扣费后为负。
- Phase 5（真实数据回测套件）：**已完成**（2024 参数敏感性 / ST A/B / 中性化 / 现金约束；2015/2020 三信号对比）。
- Phase 6（反转信号 R1/R2/R3）：代码已完成，2023 历史留出验证**未通过**（修复后日均 -0.2690%，扣费后显著为负）；2021/2022 补跑同样显著亏损（R1 日均 -0.428%/-0.459%）；因子检验确认负 IC 集中在高波动尾部，long-only 低波动端毛 alpha 近 0，见 `docs/PHASE6_REVERSAL_OOS.md`。

> ⚠️ 真实数据结论：S1/S2/S3 正向动量定义在 2015/2020/2024 均为显著负收益，**不可用于实盘**；反转信号 2023 留出样本毛收益接近 0、扣费后仍为负。**建议暂停尾盘隔夜方向，不进入模拟盘。**
>
> 第二轮代码复审响应（2026-12-19）：已修复零量成交、`next_close` 回款时序、账户 NAV/顺延/首日回撤、cutoff 股票池、跨窗老股、缺失因子、安慰剂抽样与市值中性化等 13 项检查问题；复审 `audit_checks.py` **13/13 PASS**。修复后 2024 S1 日均 -0.7628%、2023 R1 日均 -0.2690%，结论不变。详见 `docs/REVIEW_RESPONSE.md`。
>
> 严格池补跑（2026-12-21）：默认严格剔除未知 ST（`exclude_unknown_st: true`）。2024 严格池 S1 Top50 日均净 **-0.7208%**（NW t -8.63，11,568 笔）；E05 全部预登记组合仍显著负净收益（最好 random_pool Top50 -0.3066%/日、r1_legacy Top50 -0.5985%/日）；严格池 as-of 面板（240 日、1,225,823 行）E02 仍否决、E03 仍不纳入；E04 等权广度状态分层已接入真实面板：`mkt_above_vwap_share` 低状态池毛收益 -0.347%/日（超额 NW t -4.04），高状态 +0.384%/日（超额 t 2.03），属样本内描述性分层、非择时回测，指数/行业子项仍 BLOCKED；2021–2023 R1/R2/R3 严格池重跑仍全部显著负收益（2022 日均 -0.545%/-0.812%/-0.944%，2023 -0.275%/-0.319%/-0.353%）。全量测试 **116 passed**。详见 `docs/STRICT_POOL_UPDATE_2026-12-21.md`。
>
> GitHub Issue #1 复审修复（2026-12-21 晚）：已修复 P0-01 cutoff 后成交量泄漏、P0-02 单边缺失复权因子虚假盈亏、P0-03 拆股顺延盯市与结算不一致、P1-04 成交量参与率硬约束与部分成交记录、P1-05 累计 `account_return` 误当日收益、P1-06 严格 ST 池逐年×板块覆盖披露、P2-07 因果广度阈值与完整交易日序列联合 HAC；新增 `tests/test_issue1_regressions.py` 13 项合成回归/验收测试，全量测试 **129 passed**；固定配置重跑后严格池 2024 S1 Top50 日均净 **-0.9000%**（NW t -10.91，11,288 笔），随机对照 random_pool Top50 **-0.4012%**（NW t -5.60，11,461 笔），候选集合与修复前完全一致，结论不变。详见 `docs/REVIEW_ISSUE1_RESPONSE_2026-12-21.md`。

> 研究补项（2026-12-20）：R10 as-of 因子库（全天累计 VWAP、固定时钟回看等，旧 9 因子保留标注）、R11 元数据/单位/ST 未知比例审计、R12 Pearson/RankIC 分列 + HAC + 块 bootstrap + 年度/全局 FDR、R14 配置统一与 `run_manifest.json` 输出指纹；E01/E06 真实 2024 S1 收益分解显示亏损主体为收盘→次日开盘（-0.4226%/日，入场→收盘 -0.1289%/日，合计毛 -0.5481%/日），延后到 T+1 11:30 毛收益仍为 -0.2364%/日、扣费后不成立；真实 2024 as-of 面板（1,225,823 行、240 日）已完成 E02/E03/E05：VWAP 形态除不显著的持续走强（+0.026%/日）外均跑输同池，E02 否决；APL20 RankIC +0.060 但 Q5 多头端毛收益仅 +0.020%/日、APL10/20 相关 0.81，放量上涨超额 -0.089%/日，E03 不纳入；E05 全部预登记候选净收益为负（最好 random_pool Top50 -0.292%/日、r1_legacy Top20 -0.402%/日），无组合达扣费正收益门槛；2021/2022 R 信号亦显著亏损。E04 等权市场广度模块已完成，指数/行业子项 BLOCKED。全量测试当前 **129 passed**。详见 `docs/RESEARCH_UPDATE_2026-12-20.md`、`docs/FACTOR_DICTIONARY.md`、`docs/EXPERIMENT_REGISTRY.md`、`docs/DATA_ASSUMPTIONS.md`。

## 快速开始

```powershell
cd D:\股票策略\tail_close_strategy
.\\.venv\\Scripts\\python.exe -m pytest -q --basetemp "D:\\股票策略\\tail_close_strategy\\.pytest_tmp"  # 129 passed
.\\.venv\\Scripts\\python.exe scripts\\check_data.py # 检查本机离线数据
```

有数据的机器上：

```powershell
# 0) 检查数据是否就位（退出码 0 才继续）
.\\.venv\\Scripts\\python.exe scripts\\check_data.py
# 1) ST 表（涨停幅度法 + 2026 横截面）
.\\.venv\\Scripts\\python.exe scripts\\build_st_table.py --zip <股票全量数据.zip> --cross-section-dir <2026横截面目录>
# 1b) 精确涨跌停价表 + 上市退市日期表 + 市值表（回测自动优先使用；缺表时回退近似）
.\\.venv\\Scripts\\python.exe scripts\\build_limit_table.py --zip <股票全量数据.zip>
.\\.venv\\Scripts\\python.exe scripts\\build_listing_table.py
.\\.venv\\Scripts\\python.exe scripts\\build_mktcap_table.py --csv-dir <2026横截面目录> --zip <股票全量数据.zip>
# 2) 尾盘切片（可选，落盘用）
.\\.venv\\Scripts\\python.exe scripts\\build_tail_slice.py --start 20150101 --end 20260313
# 3) 回测（可选：--neutralize 板块×市值中性化；--cash-constrained 单一现金账户）
.\\.venv\\Scripts\\python.exe scripts\\run_phase1_backtest.py --start 20240101 --end 20241231 --signal S1 --top-n 50
# 3b) 未知 ST 双池 A/B（Phase 1 验收要求）
.\\.venv\\Scripts\\python.exe scripts\\run_st_ab.py --start 20240101 --end 20241231 --signal S1
# 4) 因子检验（IC / 分层 / 相关性）；--factor-family asof|both 启用 R10 新因子
.\\.venv\\Scripts\\python.exe scripts\\run_factor_validation.py --start 20240101 --end 20241231 --cutoff 14:30 --factor-family asof
# 4b) 安慰剂与 FDR（R12：RankIC/Pearson 两族、HAC、年度+全局）
.\\.venv\\Scripts\\python.exe scripts\\run_placebo_fdr.py --help
# 4a) E02/E03 形态与量价分组（读取上一步保存的 asof panel.parquet）
.\\.venv\\Scripts\\python.exe scripts\\run_pattern_analysis.py --panel outputs\\validation\\cutoff_1430_20240101_20241231_asof\\panel.parquet --out outputs\\e02_e03_patterns
# 4b) E05 简单组合对比
.\\.venv\\Scripts\\python.exe scripts\\run_baseline_compare.py --start 20240101 --end 20241231 --out outputs\\e05_baselines
# 4b2) E04 等权市场广度状态分层（严格池真实面板；默认描述性，择时检验用 mode="causal"）
.\\.venv\\Scripts\\python.exe scripts\\run_breadth_analysis.py --panel outputs\\validation_strict_2024\\cutoff_1430_20240101_20241231_asof\\panel.parquet --out outputs\\e04_breadth_strict_2024
# 4b3) 严格 ST 池逐年×板块覆盖披露
.\\.venv\\Scripts\\python.exe scripts\\report_pool_coverage.py --panel outputs\\validation_strict_2024\\cutoff_1430_20240101_20241231_asof\\panel.parquet --out outputs\\pool_coverage
# 4c) 元数据与 ST 未知比例审计（R11）
.\\.venv\\Scripts\\python.exe scripts\\run_metadata_audit.py
# 4d) 收益分段与退出时点实验（E01/E06）
.\\.venv\\Scripts\\python.exe scripts\\run_return_decomposition.py --start 20240101 --end 20241231 --signal S1 --top-n 50 --out outputs\\decomposition
# 5) 信号对比（S1/S2/S3）与参数敏感性（批量套件一次读取全部场景）
.\\.venv\\Scripts\\python.exe scripts\\run_batch_suite.py --start 20240101 --end 20241231 --out outputs/phase5
.\\.venv\\Scripts\\python.exe scripts\\run_batch_suite.py --start 20150101 --end 20151231 --out outputs/phase5_2015 --only-compare
.\\.venv\\Scripts\\python.exe scripts\\compare_signals.py --start 20240101 --end 20241231 --top-n 50
.\\.venv\\Scripts\\python.exe scripts\\run_sensitivity.py --start 20240101 --end 20241231 --signal S1
# 6) 生成验收报告草稿
.\\.venv\\Scripts\\python.exe scripts\\make_report.py --validation <validation目录> --compare <compare目录> --sensitivity <敏感性csv>
```

数据路径在 `config/data.yaml.example`（复制为 `config/data.yaml` 修改）；不含任何密码或 Token。

## 目录

```
config/       数据与回测配置示例
docs/         DATA_AUDIT / data_access_matrix / data_quality_sample_report / data_cost_estimate
              PHASE1_DESIGN / PHASE1_ST_SENSITIVITY / PHASE2_FACTOR_VALIDATION / PROJECT_STATUS
              FACTOR_DICTIONARY / EXPERIMENT_REGISTRY / DATA_ASSUMPTIONS / RESEARCH_UPDATE_2026-12-20 / STRICT_POOL_UPDATE_2026-12-21 / REVIEW_ISSUE1_RESPONSE_2026-12-21
scripts/      check_data.py / build_st_table.py / build_limit_table.py / build_listing_table.py / build_mktcap_table.py / build_tail_slice.py
              run_phase1_backtest.py / run_st_ab.py / run_factor_validation.py / run_placebo_fdr.py / run_metadata_audit.py
              run_return_decomposition.py / compare_signals.py / run_sensitivity.py / make_report.py
src/tail_close/
  config.py   读 config/data.yaml（或 example）
  data/       sessions（口径唯一来源）/ quality（质量与对账）/ universe（股票池）/ tail_slice（尾盘切片）
              limits（精确涨跌停价表）/ listing（上市退市日期表）/ market_cap（市值表）/ corporate_actions（复权因子统一口径）
  providers/  offline_jinyue（离线数据源）
  factors/    base（缩尾、z-score、中性化）/ tail_factors（旧 9 个局部窗口因子，保留兼容）/ asof_factors（R10 全天累计与固定时钟因子）
  signals/    definitions（S1=14:30 / S2=14:45 / S3=14:55，R1/R2/R3 反转）
  analysis/   validation（IC/分层/相关，RankIC+Pearson/HAC/bootstrap）/ panel（检验面板，legacy/asof/both+收益分段+分块落盘）/ patterns（E02/E03 形态与量价分组）/ baselines（E05 预登记组合）/ stats / robustness / placebo / report / decomposition（E01/E06）/ market_breadth（E04 等权广度）
  audit/      manifest（R14 运行清单与输出 SHA256）
  backtest/   engine（成本与成交记账）/ ledger（逐日持仓账本，处理 T+1 顺延、公司行为股数调整、流动性参与率）/ pipeline（端到端流水线）/ metrics（绩效指标）
tests/        synthetic 逻辑测试 + live 真实数据测试（缺数据 skip）
```

## 关键口径（不可违反）

- bar 标签 = 区间结束；沪深 241 根/日；**北交所排除**。
- **不买 ST，且严格剔除未知 ST**（2026-12-21 用户确认）：创业板/科创板 2025 年前 ST 不可判定，`exclude_unknown_st: true` 为默认，`st_known=False` 的股票不可买（2024 年末约 38.6% 的创业板/科创板样本因此被剔除）；仅显式设为 `false` 时保留未知做研究对照。严格池 2024 与 2021–2023 R 信号结果已补跑并见 `docs/STRICT_POOL_UPDATE_2026-12-21.md`；其他年份严格池结果尚未重跑，旧年份数字不得直接混引。
- `pct_chg` 为**小数单位**（0.01=1%），`_pre_close` 显式传 `pct_unit`，不按数值猜单位；费用为统一费率假设（约 0.20%/往返），非逐年历史官方费率。
- 成交价用不复权原始价；**不用前复权价当成交价**。
- 停牌填充 bar（241 根全 0）**不得当可交易 bar**；股票池停牌判定只用截至信号 cutoff 可见的分钟累计成交量，不得读取 cutoff 后成交量或当日最终日线量“解锁”。
- 复权因子双端（入场日、退出日）均有效（非空、有限且 >0）才计算公司行为；任一端缺失/非正不得静默补 1，账本隔离/顺延并记录异常（Issue #1 P0-02/P0-03）。
- 涨停买不到 → 跳过；T+1 跌停/停牌 → 顺延（DEFERRED）；买入另受入场分钟成交量 × 最大参与率（默认 10%）限制，容量不足 1 手记 `SKIP_LIQUIDITY`，超限记部分成交（Issue #1 P1-04）。
- 账户逐日收益只能取完整 NAV 的 `daily_return`；逐笔等权日收益归因需显式删除累计 `account_return` 列（Issue #1 P1-05）。
- S4 盘后固定价格：无数据，**已移出范围**。
- 合成数据测试只验证逻辑，**不得当作历史回测结果**。
