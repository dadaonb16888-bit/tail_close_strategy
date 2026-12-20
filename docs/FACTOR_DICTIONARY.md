# 因子字典（FACTOR_DICTIONARY）

更新：2026-12-20（R10 / R11 / R12 补项）
口径：所有因子只允许读取信号截止标签 `cutoff` 及之前的分钟 bar；`cutoff` 是分钟 bar 的**区间结束**标签（例如 `14:30` 表示 14:29–14:30 这一分钟），入场为之后下一根 bar 的收盘价。

## 1. 版本与兼容

- **legacy 族**（`factors/tail_factors.py`，原 9 因子）：事件表现已写入历史报告，不覆盖、不改名；语义是 14:20→cutoff 的局部窗口代理，不能与全天口径混称。
- **asof 族**（`factors/asof_factors.py`，R10 新增）：全交易日 09:30→cutoff 累计口径 + 固定分钟回看窗口；与 legacy 并存，面板通过 `factor_family=legacy|asof|both` 选择。
- 所有字段均为**不复权价格计算、原始单位**；跨日总收益另用 `adj_factor` 比值调整。

## 2. legacy 因子（保留兼容）

| 字段 | 定义 | 窗口 | 已知局限（复审 R10） |
|---|---|---|---|
| `ret_5` / `ret_10` | close_last / 倒数第 6/11 根 close − 1 | 最近 5/10 根 bar（按行号） | 缺 bar 时不是固定时间回看 |
| `vol_accel` | 最后 5 根均量 / 前 5 根均量 | 最近 10 根 | 依赖 bar 连续 |
| `amount_share` | 最后 5 根成交额 / 14:20→cutoff 成交额 | 尾盘局部 | 不是 APL10/APL20，也不是全天占比 |
| `volatility` | 可见窗口 1 分钟收益标准差 | 随 cutoff 变化（约 10/25/35 根） | S1/S2/S3 比较时窗口不固定 |
| `close_vs_vwap` | close_last / 14:20→cutoff VWAP − 1 | 尾盘局部 | 不是全天累计 VWAP |
| `high_pos` | (close − low)/(high − low) | 尾盘局部 | 不是全天 CLV |
| `day_ret` | close_last / pre_close − 1 | 开盘前收→cutoff | 未减指数/行业相对收益 |
| `rel_volume` | 累计量 / (T−1 全日量 / 241 × 可见 bar 数) | 可见窗口 | 不是过去 20 日同期均量 |

## 3. asof 因子（R10 新增）

| 字段 | 定义 | 窗口/时点 | 缺失策略 |
|---|---|---|---|
| `ret_5_fixed` / `ret_10_fixed` / `ret_20_fixed` / `ret_60_fixed` | close(≤cutoff) / close(≤cutoff−N分钟) − 1 | 固定时钟回看，跨午休按真实时间 | 目标时刻无可见 bar 则 NaN |
| `open_to_cutoff_ret` | close(cutoff) / 当日首根 open − 1 | 09:30→cutoff | 首根缺失则 NaN |
| `preclose_to_cutoff_ret` | close(cutoff) / pre_close − 1 | 前收→cutoff | pre_close 缺失则 NaN |
| `vwap_full` | Σamount / Σvolume | 09:30→cutoff 全天累计 | 成交量为 0 则 NaN |
| `close_vs_vwap_full` | close / vwap_full − 1 | 截至 cutoff | 同上 |
| `clv_full` | (close − 全天 low)/(全天 high − 全天 low) | 09:30→cutoff | 振幅 0 则 NaN |
| `vwap_slope_20` | VWAP(≤cutoff) / VWAP(≤cutoff−20分钟) − 1 | 20 分钟累计 VWAP 斜率 | 目标时刻缺失则 NaN |
| `above_vwap_share_60` | 最近 60 根中 close > 当根累计 VWAP 的占比 | 最近 60 根（固定） | 不足 60 根用可见根数，缺数据 NaN |
| `apl10_asof` / `apl20_asof` | 最近 10/20 根成交额 / 09:30→cutoff 累计成交额 | cutoff 时点已知，**不是收盘后 APL20** | 累计额为 0 则 NaN |
| `amount_accel_5_20` | (最后 5 根均额)/(最后 20 根均额) | 固定 5/20 根 | 分母 0 则 NaN |
| `rel_volume_asof` | 09:30→cutoff 累计量 / (T−1 起过去 20 日均量 / 241 × 可见 bar 数) | 过去 20 日同日累计代理 | 无历史均量时 NaN |
| `volatility_20` / `volatility_60` | 最后 20/60 根 1 分钟收益标准差 | 固定窗口 | 不足样本 NaN |
| `vwap_pattern` | 预登记形态：持续走强/回踩企稳/突破/跌破/其他/缺失 | cutoff 时点字段规则分类 | close_vs_vwap 缺失→缺失 |

### VWAP 形态判定规则（E02，预先固定不做调参）

1. **跌破**：`close_vs_vwap_full < 0`；
2. **持续走强**：`close_vs_vwap_full > 0` 且 `above_vwap_share_60 ≥ 0.8` 且 `vwap_slope_20 > 0`；
3. **回踩企稳**：`close_vs_vwap_full > 0` 且 `above_vwap_share_60 ≥ 0.5` 且 `ret_5_fixed > 0`；
4. **突破**：`close_vs_vwap_full > 0` 且 `vwap_slope_20 > 0` 且 `ret_20_fixed > 0`；
5. 其余为**其他**。优先级：跌破 > 持续走强 > 回踩企稳 > 突破。

## 4. 标签与收益段（E01/E06）

| 字段 | 定义 | 口径 |
|---|---|---|
| `fwd_ret` | T+1 开盘 × (adj_T+1 / adj_T) / 入场分钟收盘 − 1 | 含公司行为总收益，毛收益 |
| `ret_entry_to_close` | T 日 15:00 分钟收盘 / 入场价 − 1 | 入场→收盘段 |
| `ret_close_to_next_open` | T+1 开盘 × adj_ratio / T 日 15:00 收盘 − 1 | 隔夜段 |
| `r_next_open_to_*` | T+1 指定时钟价格 / T+1 开盘 − 1 | 09:35/10:00/10:30/11:30/14:55/15:00 |
| `total_to_*` | T+1 指定时钟价格 × adj_ratio / 入场价 − 1 | 入场→退出总收益；分段复合须对账一致 |

> 说明：15:00 分钟 bar 含收盘集合竞价、09:35 等为连续竞价分钟后的一分钟收盘代理；无逐笔/订单队列，不能精确复原集合竞价成交与排队。

## 5. 数据字段单位与元数据来源（R11）

| 字段 | 固定单位/口径 | 证据/限制 |
|---|---|---|
| `pct_chg` | 小数，0.01 = 1% | 2024-01-02 `close/pre_close−1` 与 `pct_chg` 最大误差 5e-7；`_pre_close` 已改为显式 `pct_unit`，不再按绝对值猜 |
| `volume` / `amount` | 股 / 元 | provider 标准化字段 |
| `timestamp` | 区间结束，Asia/Shanghai | 241 根/日；2018-08-20 起收盘集合竞价 |
| `adj_factor` | 复权因子 | 只用于跨日总收益，不作为成交价 |
| `float_shares` | 股 | cutoff 可见最后价 × 流通股本 = 流通市值 |
| 涨跌停价 | `limit_price` 派生表 | 由历史规则推算，非交易所原始字段；缺表时回退近似并需标注推断 |
| ST 状态 | 主板由涨跌停幅度推断；创业板/科创板 2025 前未知 | 2024 年末在沪深范围内未知占比 **38.59%**（见 `outputs/metadata_audit/st_unknown_by_year.csv`）；研究基线保留，执行池应严格剔除 |
| 费用 | 统一费率假设（佣金万2.5最低5元、印花税万5卖出、过户费十万分之1、双边滑点0.05%） | 2010–2026 未逐年取历史官方费率，报告不得称“各年真实费用” |

## 6. 缺失与预处理

- 因子先过滤到截止时点可交易池，再在池内做 1%/99% 缩尾、z-score、可选板块×市值中性化；全因子缺失输出 NaN，不产生候选。
- 常数因子标准化后为缺失，不参与打分；并列排序稳定。
- `vwap_pattern` 仅作为研究分层字段，不参与现有 S/R 权重。