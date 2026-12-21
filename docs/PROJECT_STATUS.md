# 项目进度（PROJECT_STATUS）

更新日期：2026-12-21（严格池补跑与 E04 等权广度状态分层接入真实面板）

| 阶段 | 内容 | 状态 |
|---|---|---|
| Phase 0 | 数据权限与数据审计（14 项任务 + 7 件交付物） | ✅ 通过 |
| Phase 1 | 数据底座：切片、股票池、因子、信号、回测引擎、流水线 | ✅ 真实数据跑通；live 测试 79 passed |
| Phase 2 | 因子检验：IC / 分层 / 相关性 / bootstrap / Welch / NW | ✅ 已跑 2015/2020/2021/2022/2023/2024 六年真实数据（方向全负，判据未通过） |
| Phase 3 | 信号对比（S1/S2/S3）、绩效指标、成本敏感性 | ✅ 已完成（2024 全量 + 2015/2020 三信号对比） |
| Phase 4 | 稳健性：安慰剂、FDR、分年一致性、参数敏感性 | ✅ 2024 参数敏感性/ST A/B/中性化/现金约束已跑；六年安慰剂 + BH-FDR 已完成（`docs/PHASE4_ROBUSTNESS.md`） |
| Phase 4+ | 逐日持仓账本（T+1 与跌停/停牌顺延真正记账）、数据到位检查、配置读取、报告渲染 | ✅ 完成 |
| Phase 4++ | 精确涨跌停价表（`data/limits.py`）、上市退市日期表（`data/listing.py`）、新股过滤、未知 ST 双池 A/B 脚本 | ✅ 完成 |
| Phase 4+++ | 市值表（`data/market_cap.py` 支持全量 zip 历史市值）+ 板块×市值中性化打分、单一现金账户约束 | ✅ 完成 |
| Phase 5 | 真实数据运行 + 验收报告 | ✅ 已生成 `docs/PHASE1_ACCEPTANCE.md` |
| Phase 6 | 反转信号 R1/R2/R3 + 默认路径缩尾 + 2023 样本外验证 | ⚠️ 已实现并跑完 2023：日均仍 -0.28%～-0.30%，未通过，见 `docs/PHASE6_REVERSAL_OOS.md` |
| 研究补项 A | R10 as-of 因子库、R12 统计检验升级、R14 配置/清单 | ✅ 已完成并通过测试（2026-12-20） |
| 研究补项 B | R11 元数据审计、E01/E06 收益分解、E04 等权广度 | ✅ 模块/审计/2024 S1 真实分解完成；见 `docs/RESEARCH_UPDATE_2026-12-20.md` |
| 研究补项 C | E02/E03 真实面板分层、E05 组合比较、2021/2022 R 回测 | ✅ 已完成（2024 真实 as-of 面板 1,225,823 行；E02 否决、E03 不纳入、E05 全候选负净收益；R1–R3 2021/2022 显著亏损） |
| 研究补项 D | E04 指数/历史行业 / 市场广度真实面板状态分层 | ✅ 等权广度已接严格池 2024 真实面板完成状态分层（见 `docs/STRICT_POOL_UPDATE_2026-12-21.md`）；指数/历史行业仍 BLOCKED（数据不足） |

## 当前机器（YING）

- 工程：`D:\股票策略\tail_close_strategy`
- 数据：`D:\BaiduNetdiskDownload\股票`（2010-01-04 ~ 2026-03-13，分钟 43.2 GB）
- 许可：本地研究可用、不得再分发；已排除北交所、不买 ST；默认严格剔除未知 ST（2026-12-21 确认）
- 测试：`129 passed`（原有 116 项 + Issue #1 13 项合成复审回归测试；含 9 个 live 测试、9 个复审回归测试、严格 ST 默认测试、R10/R11/R12/R14/E01/E04 与 E02/E03/E05/分块面板测试；pytest 需 `--basetemp D:\股票策略\tail_close_strategy\.pytest_tmp` 规避系统 Temp 权限问题）

## 真实数据结果摘要

- 因子检验（cutoff 14:30，fwd_ret=T+1 开盘/T 日 14:31 收盘−1）：
  - 2015 / 2020 / 2024 三年 9 个因子 IC 符号完全一致：`ret_5`、`ret_10`、`close_vs_vwap`、`day_ret`、`volatility` 显著为负，`volatility` 最强（IC -0.143 / -0.093 / -0.055）。
  - 分层非单调、Q5 最差；`vol_accel↔amount_share`、`close_vs_vwap↔high_pos` 相关性 >0.88。
  - 结论：尾盘动量方向为**负 alpha**，Phase 2 默认判据未通过。
- 回测（Top50，next_open，真实费用，剔北交所/ST）：
  - 2024：S1/S2/S3 日均净收益 -1.083% / -0.893% / -0.887%，NW t -9.26 / -8.91 / -9.45。
  - 2015：S1/S2/S3 日均 -1.167% / -1.227% / -0.921%，NW t -8.11 / -9.77 / -8.20。
  - 2020：S1/S2/S3 日均 -1.008% / -0.940% / -0.787%，NW t -12.31 / -13.36 / -11.44。
  - 三年全部显著负收益，方向一致；参数敏感性、ST A/B（2024）、中性化、现金约束、成本 0–3 倍下同样为负；已排除数据/代码 bug。
- 反转信号 R1/R2/R3（低波动/弱尾盘动量）2023 样本外：日均 -0.29%/-0.28%/-0.30%，逐笔毛收益约 -0.07%/日、扣费后 -0.27%/日，毛 alpha 接近 0，未通过。
- 2021/2022/2023 因子检验已补全：六年（2015/2020/2021/2022/2023/2024）IC 方向完全一致，volatility IC 六年为 -0.143/-0.093/-0.078/-0.066/-0.055/-0.055（t 绝对值均 >9）；但低波动 Q1 多头端 2021–2024 日均毛收益仅 +0.08%～+0.11%，不足以覆盖约 0.2%/笔成本。
- 结论：数据与工程底座通过验收；S1/S2/S3 正向动量不成立，反转信号 2023 样本外也不成立；六年因子证据一致指向“负 IC 集中在高波动尾部、long-only 无法变现”；**建议终止尾盘隔夜方向，不进入模拟盘**。
- 测试：81 passed（新增 2 个反转信号测试）。
- Phase 4 稳健性补充（`docs/PHASE4_ROBUSTNESS.md`）：volatility/ret_5/ret_10/close_vs_vwap 六年经 BH-FDR 校正后均显著（q<0.05）；S1 六年 p_better=1.000（恒差于随机）；R1 在 2015/2020/2024 毛收益跑赢随机，但 2021–2024 毛收益均值约 -0.024%/日、扣费后为负，跨期不稳健。

## 第二轮代码复审响应（2026-12-19）

- 复审原始结果 3 PASS / 10 FAIL；修复后 `audit_checks.py` **13 PASS / 0 FAIL**，全量测试 **90 passed**（新增 9 个复审回归测试）。
- 已修复：零量拒单、`next_close` 回款时序、逐日账户 NAV/顺延/首日回撤、cutoff 股票池、跨窗老股、缺失因子、安慰剂先抽样后合并标签、cutoff 市值中性化、公司行为复权。
- 修复后同口径基线：2024 S1 日均 **-0.7628%**（NW t -6.89，11,445 笔）；2023 R1 日均 **-0.2690%**（NW t -9.60，11,547 笔），方向性结论不变。
- 尚未完成：E02/E03 真实面板分层重跑、E05 简单基线比较、E04 指数/历史行业子项（BLOCKED）、2021/2022 R 信号回测与冻结后的独立新样本；详见 `docs/REVIEW_RESPONSE.md` 与 `docs/EXPERIMENT_REGISTRY.md`。

## 研究补项更新（2026-12-20）

- R10：`factors/asof_factors.py` 新增全天累计 VWAP、固定时钟回看 5/10/20/60 分钟动量、开盘/前收→cutoff、全天 CLV、VWAP 斜率、60 根上方占比、APL10/20_asof、量能加速、20 日同期量能分母、20/60 分钟波动率、预登记 VWAP 形态；旧 9 因子保留并标注局部窗口。`panel.py` 支持 `factor_family=legacy|asof|both` 与 `include_segments`。
- R12：`validation.py` 支持 RankIC/Pearson 双 IC、HAC/Newey-West t、块 bootstrap、平均秩分桶、逐日相关；安慰剂/FDR 分两族并同时报告年度与全局，增加方向性 p 与有限样本修正。
- R11：`pct_chg` 确认为小数并改显式 `pct_unit`；ST 未知占比 2015/2020/2023/2024 = 25.40%/27.28%/37.63%/38.59%，原“约1%”说法废止；费用明确统一费率假设非逐年历史官方费率。详见 `docs/DATA_ASSUMPTIONS.md`。
- R14：`audit/manifest.py` 接入回测/批量/因子检验/收益分解；统一配置默认值、费用与作用域。
- E01/E06（2024 S1，240 日，11,471 有效候选，毛收益）：入场→收盘 -0.1289%/日（NW t -3.50）；收盘→次日开盘 -0.4226%/日（NW t -4.36，日胜率 17.5%）；入场→次日开盘 -0.5481%/日（NW t -4.94）；延后至 T+1 11:30 的入场→退出复合毛收益 -0.2364%/日（NW t -1.44），扣约 0.20% 费用后约 -0.44%/日，不成立。复合对账最大误差 4.4e-16。详见 `docs/RESEARCH_UPDATE_2026-12-20.md`。
- E04：新增等权市场广度模块 `analysis/market_breadth.py`（上涨占比、VWAP 上方占比、中位数、离散度等）并测试；指数/历史行业缺失，BLOCKED。

## 2026-12-20 晚补跑结论

- E02 VWAP 形态（2024 全池，毛收益，超额=相对同池）：持续走强 +0.026%/日（NW t 1.48，不显著）；跌破 -0.074%（t -3.15）；回踩企稳 -0.120%（t -5.12）；突破 -0.299%（t -9.25）。**E02 否决**。
- E03 量能/APL20（2024）：APL10/APL20 RankIC +0.0455/+0.0604（HAC t 10.95/13.01），但 Q5 毛收益仅 +0.015%/+0.020%/日且 APL10/APL20 秩相关 0.81；`rel_volume_asof` RankIC -0.0827（t -12.05），Q5 -0.244%/日；放量上涨超额 -0.089%/日（t -7.98）、缩量下跌 +0.091%/日（t 4.74）。**E03 不纳入多头组合**。
- E05（2024，Top5/10/20/50，净收益）：全部候选为负。random_pool Top50 -0.292%/日；r1_legacy Top20 -0.402%/日；s1_legacy Top20 -0.660%；vwap_pullback Top50 -0.485%；volume_price Top50 -0.781%；simple_momentum Top50 -1.304%；low_volatility 因机械选中涨停横盘股大量拒单，Top50 -3.158%/日（涨停跳过 7,696 次 / 成交 2,837 笔）。**无组合达扣费正收益门槛**。
- R1/R2/R3：2021 日均净 -0.428%/-0.338%/-0.337%（R1 NW t -15.07）；2022 -0.459%/-0.568%/-0.625%（R1 t -7.59）；叠加 2023 R1 -0.269%，三年均显著亏损。
- 工程：`panel.build_eval_panel` 支持 `chunk_dir` 分块落盘；`run_factor_validation.py` 支持 `--from-panel`；修复 `evaluate_panel` 混入字符串列 `vwap_pattern` 的问题；新增 `analysis/patterns.py`、`analysis/baselines.py`、`scripts/run_pattern_analysis.py`、`scripts/run_baseline_compare.py`。

## 2026-12-21 严格池补跑与 E04（详见 `docs/STRICT_POOL_UPDATE_2026-12-21.md`）

- 口径：默认严格剔除未知 ST（`exclude_unknown_st: true`）；北交所仍排除。
- 2024 S1 Top50 基线（净）：日均 **-0.7208%**，NW t -8.63，成交 11,568 笔；旧保留未知口径 -0.7628%，方向不变。
- 2024 E05 预登记组合（Top20/Top50，净）：全部显著为负；最好 random_pool Top50 **-0.3066%**，其次 r1_legacy Top50 -0.5985%，s1_legacy Top50 -0.7208%。
- 严格池 2024 as-of 面板（240 日、1,225,823 行）与 E02/E03 毛收益：`vwap_full` RankIC -0.0486（HAC t -9.89）、`apl20_asof` +0.0507（9.68）、`rel_volume_asof` -0.0719（-11.06）；E02 仍否决、E03 仍不纳入多头组合。
- E04 等权广度状态分层：`mkt_above_vwap_share` 低状态（均值 0.139）等权池毛收益 -0.347%/日（相对全样本超额 NW t -4.04），高状态（0.792）+0.384%/日（超额 t 2.03）；`mkt_mom20_mean` 同向但不显著，`mkt_breadth_up` 无区分度。属样本内描述性分层，区间阈值含前视、非择时回测，不改变 long-only 选股结论；指数/历史行业仍 BLOCKED。
- 2021–2023 R1/R2/R3 严格池重跑（Top50，净）：2021 R1/R2/R3 日均 -0.4076%/-0.4813%/-0.5453%；2022 -0.5450%/-0.8120%/-0.9436%；2023 -0.2753%/-0.3191%/-0.3534%，三年全部显著负收益（NW t 绝对值 5.08–12.99）；2022 严格池较旧口径更深。
- 工程：新增 `daily_market_table`、`breadth_state_daily`、`breadth_state_summary`、`scripts/run_breadth_analysis.py` 与 2 项测试；全量 `116 passed`。其他年份（2015/2020 等）严格池尚未重跑。

## 2026-12-21 GitHub Issue #1 复审修复（详见 `docs/REVIEW_ISSUE1_RESPONSE_2026-12-21.md`）

- 修复全部 7 项：P0-01 cutoff 后成交量泄漏股票池、P0-02 单边缺失复权因子造成虚假盈亏、P0-03 拆股顺延持仓盯市与结算不一致、P1-04 成交量按股参与率硬约束并记录未成交/部分成交、P1-05 `daily_portfolio_returns` 不再把累计 `account_return` 当逐日收益、P1-06 严格 ST 池逐年×板块覆盖披露、P2-07 市场广度因果阈值与完整交易日联合 HAC。
- 新增 `tests/test_issue1_regressions.py` 13 项验收/回归测试，全量测试 **129 passed**（2026-12-21）。
- 修复后同配置重跑严格池 2024 S1 Top50 单基线：日均净 **-0.9000%**（NW t -10.91，11,288 笔；修复前 -0.7208%，11,568 笔）；候选集合 11,996 个完全相同；新增 280 笔容量不足拒单、4,203 笔部分成交、36 条复权异常隔离顺延（8 只股票）；方向与结论不变。
- 修复后严格池 E05 Top50 重跑：随机对照候选集合 12,000 个与修复前完全一致；random_pool Top50 日均净 **-0.4012%**（NW t -5.60，11,461 笔，修复前 -0.3066%/11,704 笔），全部 7 个预登记组合仍显著负；s1_legacy 重跑 -0.9000% 与单独基线一致。结论仍为尾盘隔夜 long-only 不成立、不进入模拟盘。
- P1-06 覆盖披露（2024 严格池面板，1,225,823 行）：主板沪可选 395,024（97.20%）、主板深 343,389（95.73%）、创业板 0（323,180 全部 ST 未知）、科创板 0（137,545 全部 ST 未知）；合计可选 738,413（60.24%）。

## 复现命令

```powershell
cd D:\股票策略\tail_close_strategy
.\\.venv\\Scripts\\python.exe -m pytest -q --basetemp "D:\\股票策略\\tail_close_strategy\\.pytest_tmp"
.\\.venv\\Scripts\\python.exe scripts\\run_factor_validation.py --start 20240101 --end 20241231 --cutoff 14:30 --factor-family asof
.\\.venv\\Scripts\\python.exe scripts\\run_metadata_audit.py
.\\.venv\\Scripts\\python.exe scripts\\run_return_decomposition.py --start 20240101 --end 20241231 --signal S1 --top-n 50 --out outputs\\decomposition
.\\.venv\\Scripts\\python.exe scripts\\run_batch_suite.py --start 20240101 --end 20241231 --out outputs\\phase5
.\\.venv\\Scripts\\python.exe scripts\\run_batch_suite.py --start 20200101 --end 20201231 --out outputs\\phase5_2020 --only-compare
.\\.venv\\Scripts\\python.exe scripts\\run_pattern_analysis.py --panel outputs\\validation\\cutoff_1430_20240101_20241231_asof\\panel.parquet --out outputs\\e02_e03_patterns
.\\.venv\\Scripts\\python.exe scripts\\run_baseline_compare.py --start 20240101 --end 20241231 --out outputs\\e05_baselines
.\\.venv\\Scripts\\python.exe scripts\\run_batch_suite.py --start 20210101 --end 20211231 --out outputs\\batch_R_2021 --only-compare --signal-set reversal
.\\.venv\\Scripts\\python.exe scripts\\run_batch_suite.py --start 20220101 --end 20221231 --out outputs\\batch_R_2022 --only-compare --signal-set reversal
.\\.venv\\Scripts\\python.exe scripts\\run_breadth_analysis.py --panel outputs\\validation_strict_2024\\cutoff_1430_20240101_20241231_asof\\panel.parquet --out outputs\\e04_breadth_strict_2024
```
