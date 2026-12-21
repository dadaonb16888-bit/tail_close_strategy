# 数据与假设登记（DATA_ASSUMPTIONS）

更新：2026-12-20（对应复审 R11 / R14）
对象：本机离线研究数据（`D:\BaiduNetdiskDownload\股票`），仅本地研究使用、不再分发。

## 1. 数据源与范围

| 项 | 事实 | 来源/校验 |
|---|---|---|
| 日线 | `A股分钟数据\1d_price.zip`，含 `open/high/low/close/pre_close/pct_chg/volume/amount` 等 | 2024-01-02 `close/pre_close−1` 与 `pct_chg` 最大误差 5e-7 |
| 分钟线 | `A股分钟数据\1m_price_zip\{year}.zip`，241 根/日，`timestamp` 为区间结束标签（13:01 存在、13:00 不存在） | 2024-01-02 122.8 万行；09:30 + 09:31–11:30 + 13:01–15:00 |
| 研究窗口 | 日线/分钟可对账截至 2026-03-13 | `config/data.yaml` `research_window_end` |
| 复权 | `adj_factor` 只用于跨日总收益比值，不用于成交价 | 账本/面板 |
| 元数据 | `listing.parquet`、`st_table`、`limit_price`、`mktcap`、`float_shares` | 本机 `data/metadata`、`data/processed` |

## 2. 字段单位（已固定，不猜测）

| 字段 | 单位/口径 | 说明 |
|---|---|---|
| `pct_chg` | **小数**（0.01=1%） | `pipeline._pre_close` 已改为显式 `pct_unit="decimal"|"percent"`，不再用 `abs(pct_chg)>1` 猜单位 |
| `volume` | 股 | 零量 bar 不成交（`SKIP_NO_VOLUME`）；买入另有分钟成交量 × 最大参与率（默认 10%）的股数容量上限，不足 1 手记 `SKIP_LIQUIDITY`，超限记部分成交（P1-04） |
| `amount` | 元 | 全天累计 VWAP = Σamount/Σvolume |
| 价格 | 不复权成交价 | 仅收益核算用 `adj_factor` 比值调整含分红/拆股总回报 |
| `timestamp` | Asia/Shanghai，区间结束 | 14:30 表示 14:29–14:30，入场为之后下一根（14:31）收盘 |
| `limit_price` | 派生表（按历史涨跌停规则推算） | **非交易所原始字段**；缺失时回退近似并标注推断 |
| 市值 | cutoff 可见最后价 × 流通股本 | 中性化不使用收盘价，避免未来信息 |

## 3. 股票池与 ST 口径（R11 审计重点）

- 范围：沪深 A 股，排除北交所（`exclude_bse=true`）。
- ST：用户明确“不买 ST”，研究基线 `exclude_st=true`，但创业板/科创板 2025 年前不能用涨跌停幅度（同为 20%）推断 ST，标记 `st_known=false`。
- `scripts/run_metadata_audit.py` 实测在沪深范围内 **ST 未知占比**：

| 年末交易日 | 范围内股票 | ST=true | ST 已知 | 未知占比 |
|---|---:|---:|---:|---:|
| 2015-12-31 | 2,807 | 41 | 2,094 | 25.40% |
| 2020-12-31 | 4,142 | 197 | 3,012 | 27.28% |
| 2023-12-29 | 5,115 | 95 | 3,190 | 37.63% |
| 2024-12-31 | 5,149 | 95 | 3,162 | 38.59% |

> 未知主要来自创业板/科创板整板不可判定，**不代表这些股票都是 ST**。研究基线保留未知仅用于与历史结果对照；**执行口径应 `drop_unknown_st=True`**（`config/data.yaml.example` 的 `metadata_contract.strict_unknown_st_for_execution=true`）。此前文档中“残留估计约 1%”的说法已废止。

- 审计输出：`outputs/metadata_audit/metadata_summary.json`、`st_unknown_by_year.csv`。
- 其他过滤：新股（listing 首日/上市天数）、停牌/零量、涨停无法买入等由 `universe`/`ledger` 记录拒绝原因。

## 4. 费用假设与限制

- 采用**统一费率假设**（非逐年官方费率）：佣金 0.00025（最低 5 元）、印花税卖出 0.0005、过户费 0.00001、双边滑点 0.0005，合计约 **0.20%/笔**（买+卖约 0.4% 往返，具体随成交额与最低佣金变化）。
- 复权口径（P0-02/P0-03）：`adj_factor` 双端有效（非空、有限且 >0）才计算公司行为；任一端缺失/非正时面板 `fwd_ret=NaN` 并写 `adj_valid/adj_status`，账本入场隔离 `SKIP_ADJ_INVALID`、退出顺延 `DEFERRED_ADJ_INVALID` 并记入 `ledger.adj_anomalies`，禁止静默补 1。公司行为通过调整持仓股数 `shares *= adj_now/last_adj` 同步盯市与结算。
- 2010–2026 印花税/过户费实际标准多次调整（如印花税历史上 0.1%→2023-08 降至 0.05%），本项目**未逐年取历史官方费率**；报告只能称“统一费率假设”，不得称“各年真实费用”。成本敏感性以 0–3 倍手续费情景单列。
- 无逐笔/订单队列：不能精确复原集合竞价成交与排队；15:00 bar 含收盘集合竞价，只能作为分钟级代理；`09:35` 等退出时点为一分钟收盘代理。
- 盘后固定价格（S4）：2026-07-06 起才实施，数据止于 2026-03-13，登记不可得。

## 5. 不可得数据（登记 BLOCKED）

| 数据 | 影响 | 处理 |
|---|---|---|
| 2015 前/精确历史行业映射 | E04 行业相对强度/行业广度 | 登记 BLOCKED，不用当前行业回填 |
| 官方指数全量日线在因子面板的接入 | E04 指数趋势、相对强弱 | 用等权市场广度代理；指数项 BLOCKED |
| 逐笔/订单队列/集合竞价明细 | 精确成交价与排队 | 分钟 bar 代理并注明误差 |
| 2026 前创业板/科创板 ST 字段 | 严格 ST 过滤 | 显示未知比例，提供严格剔除开关 |
| 历史股吧/公告情绪等 | — | 未纳入 |

## 6. 复现与审计

- 配置入口：`tail_close.config.load_config`、`cost_model_from_config`、`scope_from_config`；`config/data.yaml` 不入库，示例见 `config/data.yaml.example`。
- 运行清单：`scripts/run_phase1_backtest.py`、`run_batch_suite.py`、`run_factor_validation.py`、`run_return_decomposition.py` 输出 `run_manifest.json`，记录命令、配置及 SHA256、Python/包版本、数据覆盖与 listing 指纹、输出文件 SHA256；本机无 git CLI 时 `git_sha` 为 null，以 GitHub 提交记录为准。
- 测试：全量 `107 passed`（2026-12-20，`.\\.venv\\Scripts\\python.exe -m pytest -q --basetemp "D:\\股票策略\\tail_close_strategy\\.pytest_tmp"`）。
