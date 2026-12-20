# 项目进度（PROJECT_STATUS）

更新日期：2026-12-16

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

## 当前机器（YING）

- 工程：`D:\股票策略\tail_close_strategy`
- 数据：`D:\BaiduNetdiskDownload\股票`（2010-01-04 ~ 2026-03-13，分钟 43.2 GB）
- 许可：本地研究可用、不得再分发；已排除北交所、不买 ST
- 测试：`90 passed`（含 9 个 live 测试与 9 个复审回归测试；pytest 需 `--basetemp D:\股票策略\tail_close_strategy\.pytest_tmp` 规避系统 Temp 权限问题）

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
- 2021/2022/2023 因子检验已补全：六年（2015/2020/2021/2022/2023/2024）IC 方向完全一致，volatility IC 六年为 -0.143/-0.093/-0.078/-0.066/-0.055/-0.055（t 绝对值均 >9）；但低波动 Q1 多头端 2021–2024 日均毛收益仅 +0.08%～+0.11%，不足以覆盖约 0.2%/笔成本；六年因子证据一致指向“负 IC 集中在高波动尾部、long-only 无法变现”；**建议终止尾盘隔夜方向，不进入模拟盘**。
- 测试：81 passed（新增 2 个反转信号测试）。
- Phase 4 稳健性补充（`docs/PHASE4_ROBUSTNESS.md`）：volatility/ret_5/ret_10/close_vs_vwap 六年经 BH-FDR 校正后均显著（q<0.05）；S1 六年 p_better=1.000（恒差于随机）；R1 在 2015/2020/2024 毛收益跑赢随机，但 2021–2024 毛收益均值约 -0.024%/日、扣费后为负，跨期不稳健。

## 第二轮代码复审响应（2026-12-19）

- 复审原始结果 3 PASS / 10 FAIL；修复后 `audit_checks.py` **13 PASS / 0 FAIL**，全量测试 **90 passed**（新增 9 个复审回归测试）。
- 已修复：零量拒单、`next_close` 回款时序、逐日账户 NAV/顺延/首日回撤、cutoff 股票池、跨窗老股、缺失因子、安慰剂先抽样后合并标签、cutoff 市值中性化、公司行为复权。
- 修复后同口径基线：2024 S1 日均 **-0.7628%**（NW t -6.89，11,445 笔）；2023 R1 日均 **-0.2690%**（NW t -9.60，11,547 笔），方向性结论不变。
- 尚未完成：R10–R12 研究补项、E01–E06 扩展实验、因子检验面板重跑；详见 `docs/REVIEW_RESPONSE.md`。

## 复现命令

```powershell
cd D:\股票策略\tail_close_strategy
.\.venv\Scripts\python.exe -m pytest -q --basetemp "D:\股票策略\tail_close_strategy\.pytest_tmp"
.\.venv\Scripts\python.exe scripts\run_factor_validation.py --start 20240101 --end 20241231 --cutoff 14:30
.\.venv\Scripts\python.exe scripts\run_batch_suite.py --start 20240101 --end 20241231 --out outputs/phase5
.\.venv\Scripts\python.exe scripts\run_batch_suite.py --start 20200101 --end 20201231 --out outputs/phase5_2020 --only-compare
```