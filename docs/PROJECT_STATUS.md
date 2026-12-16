# 项目进度（PROJECT_STATUS）

更新日期：2026-12-16

| 阶段 | 内容 | 状态 |
|---|---|---|
| Phase 0 | 数据权限与数据审计（14 项任务 + 7 件交付物） | ✅ 通过（旧机实测；当前机已重建文档） |
| Phase 1 | 数据底座：切片、股票池、因子、信号、回测引擎、流水线 | ✅ 代码+文档完成，待真实数据跑 live |
| Phase 2 | 因子检验：IC / 分层 / 相关性 / bootstrap / Welch / NW | ✅ 框架完成，待真实数据运行 |
| Phase 3 | 信号对比（S1/S2/S3）、绩效指标、成本敏感性 | ✅ 框架完成（`compare_signals.py`） |
| Phase 4 | 稳健性：安慰剂、FDR、分年一致性、参数敏感性 | ✅ 框架完成（`placebo.py` / `robustness.py` / `run_sensitivity.py`） |
| Phase 4+ | 逐日持仓账本（T+1 与跌停/停牌顺延真正记账）、数据到位检查、配置读取、报告渲染 | ✅ 完成 |
| Phase 4++ | 精确涨跌停价表（`data/limits.py`）、上市退市日期表（`data/listing.py`）、新股过滤、未知 ST 双池 A/B 脚本 | ✅ 完成 |
| Phase 4+++ | 市值表（`data/market_cap.py`）+ 板块×市值中性化打分（`--neutralize`）、单一现金账户约束（`--cash-constrained`） | ✅ 完成 |
| Phase 5 | 真实数据运行 + 验收报告 | ⏳ 缺真实数据 |

## 当前机器

- 工程：`D:\股票策略\tail_close_strategy`
- 数据：**无**（旧机 `D:\BaiduNetdiskDownload\股票` 不在此机器上；`scripts/check_data.py` 已确认）
- 测试：`70 passed, 9 skipped`（live 自动 skip）

## 数据到位后的一键流程

```powershell
cd D:\股票策略\tail_close_strategy

# 1) ST 表
.\.venv\Scripts\python.exe scripts\build_st_table.py --zip <股票全量数据.zip> --cross-section-dir <2026横截面目录>
# 2) live 测试（时间戳口径 + 分钟/日线对账）
.\.venv\Scripts\python.exe -m pytest -m live -q
# 3) 因子检验
.\.venv\Scripts\python.exe scripts\run_factor_validation.py --start 20240101 --end 20241231 --cutoff 14:30
# 4) S1/S2/S3 对比回测
.\.venv\Scripts\python.exe scripts\compare_signals.py --start 20240101 --end 20241231 --top-n 50
# 5) top_n × 卖出规则 敏感性
.\.venv\Scripts\python.exe scripts\run_sensitivity.py --start 20240101 --end 20241231 --signal S1
```

## Phase 1 验收前必须补齐（回顾）

1. 真实数据到位、live 测试全绿；
2. pipeline 的近似涨停价 → 换成单票 CSV 的「当日涨停价」；
3. 补历史流通市值 → 才能做真正的市值中性化；
4. 输出 `docs/PHASE1_ACCEPTANCE.md`（真实数据结果，不得用合成数据顶替）。