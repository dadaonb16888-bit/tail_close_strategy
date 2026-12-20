# tail_close_strategy

A 股尾盘买入策略研究系统。口径：**T 日尾盘信号 → T 日尾盘买入 → T+1 卖出**。

- Phase 0（数据权限与数据审计）：**已通过**，交付物见 `docs/DATA_AUDIT.md` 等。
- Phase 1（数据底座、因子与回测框架）：**真实数据验收通过**（2015/2020/2024 已跑；第二轮复审 13 项检查已全部修复并通过，2024 S1 修复后日均 -0.7628%）。
- Phase 2（因子检验）：**已完成六年真实数据检验**（2015/2020/2021/2022/2023/2024）：六年 IC 方向全负，volatility IC 六年均显著；但低波动多头端 2021–2024 日均毛收益仅 +0.08%～+0.11%，扣费后无法盈利；详见 `docs/PHASE2_FACTOR_VALIDATION.md` 与 `docs/PHASE1_ACCEPTANCE.md`。
- Phase 4（稳健性）：六年安慰剂 + BH-FDR 已完成，见 `docs/PHASE4_ROBUSTNESS.md`；S1 六年均显著差于随机，R1 仅在 2015/2020/2024 毛收益跑赢随机，2021–2024 扣费后为负。
- Phase 5（真实数据回测套件）：**已完成**（2024 参数敏感性 / ST A/B / 中性化 / 现金约束；2015/2020 三信号对比）。
- Phase 6（反转信号 R1/R2/R3）：代码已完成，2023 历史留出验证**未通过**（修复后日均 -0.2690%，扣费后显著为负）；2023 因子检验确认负 IC 集中在高波动尾部，long-only 低波动端毛 alpha 近 0，见 `docs/PHASE6_REVERSAL_OOS.md`。

> ⚠️ 真实数据结论：S1/S2/S3 正向动量定义在 2015/2020/2024 均为显著负收益，**不可用于实盘**；反转信号 2023 留出样本毛收益接近 0、扣费后仍为负。**建议暂停尾盘隔夜方向，不进入模拟盘。**
>
> 第二轮代码复审响应（2026-12-19）：已修复零量成交、`next_close` 回款时序、账户 NAV/顺延/首日回撤、cutoff 股票池、跨窗老股、缺失因子、安慰剂抽样与市值中性化等 13 项检查问题；复审 `audit_checks.py` **13/13 PASS**，全量测试 **90 passed**。修复后 2024 S1 日均 -0.7628%、2023 R1 日均 -0.2690%，结论不变。详见 `docs/REVIEW_RESPONSE.md`。

## 快速开始

```powershell
cd D:\股票策略\tail_close_strategy
.\.venv\Scripts\python.exe -m pytest -q --basetemp "D:\股票策略\tail_close_strategy\.pytest_tmp"  # 90 passed
.\.venv\Scripts\python.exe scripts\check_data.py # 检查本机离线数据
```

有数据的机器上：

```powershell
# 0) 检查数据是否就位（退出码 0 才继续）
.\.venv\Scripts\python.exe scripts\check_data.py
# 1) ST 表（涨停幅度法 + 2026 横截面）
.\.venv\Scripts\python.exe scripts\build_st_table.py --zip <股票全量数据.zip> --cross-section-dir <2026横截面目录>
# 1b) 精确涨跌停价表 + 上市退市日期表 + 市值表（回测自动优先使用；缺表时回退近似）
.\.venv\Scripts\python.exe scripts\build_limit_table.py --zip <股票全量数据.zip>
.\.venv\Scripts\python.exe scripts\build_listing_table.py
.\.venv\Scripts\python.exe scripts\build_mktcap_table.py --csv-dir <2026横截面目录> --zip <股票全量数据.zip>
# 2) 尾盘切片（可选，落盘用）
.\.venv\Scripts\python.exe scripts\build_tail_slice.py --start 20150101 --end 20260313
# 3) 回测（可选：--neutralize 板块×市值中性化；--cash-constrained 单一现金账户约束）
.\.venv\Scripts\python.exe scripts\run_phase1_backtest.py --start 20240101 --end 20241231 --signal S1 --top-n 50
# 3b) 未知 ST 双池 A/B（Phase 1 验收要求）
.\.venv\Scripts\python.exe scripts\run_st_ab.py --start 20240101 --end 20241231 --signal S1
# 4) 因子检验（IC / 分层 / 相关性）
.\.venv\Scripts\python.exe scripts\run_factor_validation.py --start 20240101 --end 20241231 --cutoff 14:30
# 5) 信号对比（S1/S2/S3）与参数敏感性（批量套件一次读取全部场景）
.\.venv\Scripts\python.exe scripts\run_batch_suite.py --start 20240101 --end 20241231 --out outputs/phase5
.\.venv\Scripts\python.exe scripts\run_batch_suite.py --start 20150101 --end 20151231 --out outputs/phase5_2015 --only-compare
.\.venv\Scripts\python.exe scripts\compare_signals.py --start 20240101 --end 20241231 --top-n 50
.\.venv\Scripts\python.exe scripts\run_sensitivity.py --start 20240101 --end 20241231 --signal S1
# 6) 生成验收报告草稿
.\.venv\Scripts\python.exe scripts\make_report.py --validation <validation目录> --compare <compare目录> --sensitivity <敏感性csv>
```

数据路径在 `config/data.yaml.example`（复制为 `config/data.yaml` 修改）；不含任何密码或 Token。

## 目录

```
config/       数据与回测配置示例
docs/         DATA_AUDIT / data_access_matrix / data_quality_sample_report / data_cost_estimate
              PHASE1_DESIGN / PHASE1_ST_SENSITIVITY / PHASE2_FACTOR_VALIDATION / PROJECT_STATUS
scripts/      check_data.py / build_st_table.py / build_limit_table.py / build_listing_table.py / build_mktcap_table.py / build_tail_slice.py
              run_phase1_backtest.py / run_st_ab.py / run_factor_validation.py / compare_signals.py / run_sensitivity.py / make_report.py
src/tail_close/
  config.py   读 config/data.yaml（或 example）
  data/       sessions（口径唯一来源）/ quality（质量与对账）/ universe（股票池）/ tail_slice（尾盘切片）
              limits（精确涨跌停价表）/ listing（上市退市日期表）/ market_cap（市值表）
  providers/  offline_jinyue（离线数据源）
  factors/    base（缩尾、z-score、中性化）/ tail_factors（9 个尾盘因子）
  signals/    definitions（S1=14:30 / S2=14:45 / S3=14:55）
  analysis/   validation（IC/分层/相关）/ panel（检验面板）/ stats（bootstrap、Welch、Newey-West、FDR）/ robustness / placebo / report
  backtest/   engine（成本与成交记账）/ ledger（逐日持仓账本，T+1 顺延）/ pipeline（端到端流水线）/ metrics（绩效指标）

tests/        synthetic 逻辑测试 + live 真实数据测试（缺数据 skip）
```

## 关键口径（不可违反）

- bar 标签 = 区间结束；沪深 241 根/日；**北交所排除**。
- **不买 ST**；创业板/科创板 2025 年前 ST 不可判定 → 默认保留并标 `st_known=False`（可切换严格模式）。
- 成交价用不复权原始价；**不参与前复权价当成交价**。
- 停牌填充 bar（241 根全 0）**不得当可交易 bar**。
- 涨停买不到 → 跳过；T+1 跌停/停牌 → 顺延（DEFERRED）。
- S4 盘后固定价格：无数据，**已移出范围**。
- 合成数据测试只验证逻辑，**不得当作历史回测结果**。