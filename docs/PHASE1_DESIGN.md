# Phase 1 设计说明：数据底座、因子与回测框架

> 状态：代码与框架已完成，**已在真实数据上运行**（2015/2020/2024，live 测试 79 passed），真实结果见 `docs/PHASE1_ACCEPTANCE.md`。
> 合成数据测试只验证代码路径，**不代表任何策略有效性结论**。

## 1. 范围与口径

| 项 | 结论 | 依据 |
|---|---|---|
| 股票范围 | 沪深 A 股（主板沪/主板深/创业板/科创板），**剔除北交所** | `sessions.IN_SCOPE_BOARDS` |
| ST | 剔除；创业板/科创板 2025 年前不可判定 → 默认保留并标 `st_known=False`，可切换 `drop_unknown_st=True` | `docs/PHASE1_ST_SENSITIVITY.md` |
| bar 标签 | 区间结束（13:01 存在、13:00 不存在） | Phase 0 实测 |
| 每日 bar 数 | 沪深 241 根 | Phase 0 实测 |
| 研究窗口 | 2010-01-04 ~ 2026-03-13（日线可对账的最后一天） | Phase 0 实测 |
| 成交价 | 不复权原始价；**绝不用前复权价当成交价** | 交付包约束 |
| 停牌 | 分钟侧 241 根全 0 + OHLC=前收 → 判停牌，**不得当可交易 bar** | Phase 0 实测 |

## 2. 模块结构

```
src/tail_close/
├── data/
│   ├── sessions.py        # 交易时段、板块、bar 标签网格（口径唯一来源）
│   ├── quality.py         # 数据质量检查 + 分钟/日线对账
│   ├── universe.py        # 股票池：北交所/ST/停牌/日线缺失剔除
│   └── tail_slice.py      # 尾盘切片 14:20-15:00（41 根）
├── providers/
│   └── offline_jinyue.py  # 离线数据源（1m_price_zip + 1d_price.zip）
├── factors/
│   ├── base.py            # 缩尾、z-score、rank、板块+市值中性化
│   └── tail_factors.py    # 9 个尾盘因子（截止时点严格可见）
├── signals/
│   └── definitions.py     # S1/S2/S3 信号：权重 → 合成分 → TopN
└── backtest/
    ├── engine.py          # 成本模型 + 单日成交记账（涨停跳过/跌停顺延）
    └── pipeline.py        # 端到端流水线：日线→池→信号→成交→汇总
```

## 3. 尾盘切片（`data/tail_slice.py`）

- 标签网格：14:20 ~ 14:57（38 根）+ 14:58 / 14:59 / 15:00（3 根）= **41 根**。
- 起点取 14:20 而不是 14:30：保证 S1=14:30 时也有 11 根可见 bar（`ret_5`/`ret_10`/`vol_accel` 需要）。
- 落盘：`{out_dir}/year=YYYY/trade_date=YYYYMMDD.parquet`。
- 全量 31 根切成 41 根后，存储估算从 30–45 GB 上升到 **40–60 GB**（见 `data_cost_estimate.md`）。

## 4. 因子（`factors/tail_factors.py`）

全部只用 `标签 <= cutoff` 的 bar，`test_no_lookahead` 锁死：把 cutoff 之后的 bar 全删掉，因子必须一模一样。

| 因子 | 定义 | 经济含义 |
|---|---|---|
| `ret_5` | close(cutoff) / close(cutoff−5) − 1 | 尾盘 5 分钟动量 |
| `ret_10` | close(cutoff) / close(cutoff−10) − 1 | 尾盘 10 分钟动量 |
| `vol_accel` | 最后 5 根均量 / 前 5 根均量 | 尾盘放量加速 |
| `amount_share` | 最后 5 根成交额 / 可见窗口成交额 | 成交额集中度 |
| `volatility` | 可见窗口 1 分钟收益 std | 尾盘波动 |
| `close_vs_vwap` | close / VWAP(可见窗口) − 1 | 收盘相对 VWAP 强弱 |
| `high_pos` | (close − low) / (high − low) 可见窗口 | 日内位置 |
| `day_ret` | close / pre_close − 1 | 当日至今涨跌幅 |
| `rel_volume` | 可见窗口量 / (T−1 量 / 241 × 可见 bar 数) | 相对量能 |

标准化（`factors/base.py`）：1%/99% 缩尾 → 板块×市值 5 档分层去均值 → z-score。市值列 `float_mv` 由 `scripts/build_mktcap_table.py` 从 2026 金玥横截面生成（`data/metadata/mktcap/year=2026.parquet`），**历史年份无市值 → 退化为仅按板块中性化**。
打分中性化默认关闭；`BacktestConfig.size_neutral=True`（CLI `--neutralize`）开启后 `run_signal` 用 `prepare_factor` 做横截面中性化。

## 5. 信号（`signals/definitions.py`）

| 信号 | cutoff | 默认权重（起点，不是结论） | top_n |
|---|---|---|---|
| S1 | 14:30 | ret_5 0.4 / vol_accel 0.3 / close_vs_vwap 0.3 | 50 |
| S2 | 14:45 | ret_5 0.35 / vol_accel 0.25 / close_vs_vwap 0.2 / rel_volume 0.2 | 50 |
| S3 | 14:55 | ret_5 0.3 / vol_accel 0.25 / amount_share 0.2 / high_pos 0.25 | 50 |

- S4（盘后固定价格）**已移出范围**：本地数据无盘后固定价格记录，不可回测。
- 选股只在当日 `tradable=True` 的池内进行。

## 6. 回测口径（`backtest/engine.py` + `pipeline.py`）

- **入场**：信号时点之后下一根 bar 的收盘价（14:31 / 14:46 / 14:56），不偷用信号时点的价。
- **卖出**：T+1 日线开盘价（可配 `next_close`）。
- **涨停买不到** → `SKIP_LIMIT_UP`；**T+1 跌停/停牌/无价** → `DEFERRED`（顺延，需后续处理）。
- **费用**：佣金 0.025%（最低 5 元）+ 印花税 0.05%（卖出）+ 过户费 0.001% + 双边滑点 0.05%。
- **涨跌停价**：`pipeline` 现在优先读 `data/metadata/limit_price/year=YYYY.parquet`（由 `scripts/build_limit_table.py` 从单票全量 CSV 的「当日涨停价」生成，含真实跌停价）；
  表缺失时才回退「前收 × (1 ± 幅度) 四舍五入」近似（主板 10%、创业板 2020-08-24 前 10% 之后 20%、科创板 20%）。
  `BacktestConfig.use_limit_table=False` 可强制近似。
- **新股过滤**：`scripts/build_listing_table.py` 生成 `data/metadata/listing.parquet`（首个/最后出现日、出现天数）；
  `BacktestConfig.min_listing_days=N` 时剔除上市不足 N 个交易日的新股（表中查不到按新股处理）。默认不过滤。
- 组合层面：等权分配资金，`capital / len(selected)`，按 100 股取整。
  - 默认：每笔独立定额（无总现金约束，顺延持仓期间占用会超过 100%）；
  - `BacktestConfig.cash_constrained=True`（CLI `--cash-constrained`）：单一现金账户，开仓扣现金（含费用，按 100 股向下取整直到买得起）、平仓回现金，现金不足记 `SKIP_SIZE`。

## 7. 端到端流水线

```
scripts/build_st_table.py      # 生成 data/metadata/st_table/year=YYYY.parquet
scripts/build_tail_slice.py    # 生成 data/processed/tail_slice/year=YYYY/trade_date=YYYYMMDD.parquet
scripts/run_phase1_backtest.py # 读取原始数据 → 池 → 信号 → 成交 → outputs/backtest/
```

`run_phase1_backtest.py` 直接读原始 zip 数据（不依赖已切片的 parquet），每天：
加载 1 分钟 → 尾盘切片 → 可交易池 → 因子 → 信号 → 入场价（cutoff 下一根 bar 收盘）→ T+1 开盘卖出 → 成本记账。

## 8. 测试

```
.venv\Scripts\python.exe -m pytest -q
```
- synthetic 测试（`-m synthetic`）：切片、因子防未来函数、信号打分、成本公式、涨停跳过/跌停顺延、端到端流水线。
- live 测试（`-m live`，`tests/test_data_timestamp.py`、`test_minute_daily_reconciliation.py`）：需要 `D:\BaiduNetdiskDownload\股票`，缺数据自动 skip（不伪造）。
- 当前结果：**29 passed，9 skipped**（live 全部 skip）。

## 9. Phase 1 验收前必须补齐

1. 把离线数据放回可访问路径（或改 `config/data.yaml` 的 root），跑通 live 测试。
2. 运行 `scripts/build_limit_table.py` 落真实涨跌停价表（pipeline 已能优先读表，缺表才回退近似）。
3. 补市值/流通股本列（2026 横截面 CSV 有 `流通股本（股）`、`总市值（元）`；历史需另找）→ 才能做真正的市值中性化。
4. 跑三年（如 2015/2020/2024）S1/S2/S3 各自 TopN 的基线统计，并做「含/不含未知 ST」A/B。
5. 输出 `docs/PHASE1_ACCEPTANCE.md`（真实数据结果，不得用合成数据替代）。
