# 尾强隔夜研究入口

关联 #1、#2。独立于旧 S1。主比较为 V1.1 对 V1.0 的次日 09:45 账户收益差。2024 年用于开发，未独立验收全年收益。

## 运行

```powershell
python scripts/run_tail_strength.py --root D:/行情 --pit D:/历史时点 --start 20240101 --end 20241231 --out outputs/tail_strength_2024_01
```

输出目录必须不存在。根目录使用 OfflineDataset 的 A股分钟数据/1d_price.zip 和 1m_price_zip/YYYY.zip。时间为上海本地分钟结束时刻，股数、元、非累计成交量和金额。日线须有 open、close、volume。另需以下独立时点数据，仓库没有附带真实行情。

- pit/calendar.txt 每行一个 YYYYMMDD，按独立交易日历升序，包括至少 21 个预热日、全部信号日和退出日。追加退出日期直至所有头寸平仓或如实报告未平仓。
- pit/YYYYMMDD.parquet 每个当日属于沪深 A 股的证券一行，含当时仍上市而现已退市者，停牌也保留。trade_date 为 YYYYMMDD，security_id 与行情代码一致，is_st 为可空布尔值，未知排除，suspended 为已知停牌布尔值。pre_close、up_limit、down_limit 为参考昨收及精确涨跌停价，float_shares、total_shares 为当时流通和总股本（股），adj_factor 为当日可得正复权因子。禁止从当日最终市值、成交量或最新身份反推信号。旧版市值表仅有总市值，不能充当总股本。需在数据源侧核验时点、单位及上市区间。
- 缺整日或无可评估股票时终止，部分缺失以 reason 和覆盖率披露。观察池只纳入有完整前 20 个交易日日线、有效前五日成交量及信号前分钟网格的股票。预热多读一天。历史价折到当日基准。市场广度另算，按当时非停牌、有成交、有效分钟与昨收的沪深股票统计，含身份已知为 ST 或未知的股票。报告同时给出分子、分母和相对当日身份表的覆盖率。

## 四版与执行

每分钟检查 14:30 至 14:50。V1.0 涨幅 3%—5%，前 20 日至少一次封涨停，换手 5%—10%，流通或总市值 50 亿至 200 亿，累计每分钟均量高于前五日均量除以 240。累计量额含 09:30，09:31 起至少 75% 分钟且最近 30 分钟均不低于各时点累计均价。V1.1 另要求价格 > MA5 > MA10 且 MA5 向上。V1.2 再要求 MA10 > MA20 且两者均向上。V1.3 仅在 V1.1 上要求有效上涨比例至少 45%。

首次符合后下一分钟收盘价代理入场，不补单。并列按证券代码升序。每账户 100 万元，每票预算 10 万元，最多五只。买入参与率 10%，科创板 200 股起按股递增，其余按 100 股。四个退出场景分别为开盘、09:35、09:45 和 10:00。开盘价搭配 09:30 合并分钟成交量作为容量代理，其他用对应分钟收盘价和分钟量。退出时跌停、无有效价格或容量不足则整笔顺延至下一交易日相同时点。仅属研究假设，未验证盘口排队、真实成交或分红到账时间。

## 核验

逐日 parquet 保存每股每分钟首个排除原因与四版信号。coverage_1430.csv 是首个时点的分板块覆盖，signal_counts.csv 为逐日去重数。各实验目录含入场、交易、异常和净值。filtered_out.csv 按整日证券键识别完全被趋势过滤的基准记录，含未成交，比较收益应只取 FILLED。summary.csv 的成交率按有成交的信号数计算，未平仓或估值缺失不发布账户指标。paired.csv 按共同日历做 V1.1 减 V1.0，至少 20 日后使用 5 日循环分块、2000 次重采样报告均值 95% 区间。manifest.json 是完成标记，缺失时不能引用该次运行。

```powershell
python -m pytest -q tests/test_issue1_followup.py tests/test_tail_strength.py
```

测试用小样本 ZIP/Parquet，覆盖文件读取、未来扰动、容量、广度、等值边界、未平仓和现金核对。合成结果不代表实际表现。

## 先导入，再预检

如果已有逐日 PIT 文件，可以省略两个导入参数。也可以一次性从完整的历史时点长表导入到新目录，表头如下。CSV 为 UTF-8，Parquet 中证券代码也必须是文本。日期为八位数字，布尔值用 0/1 或 True/False。缺失 ST 保持空值，禁止把未知停牌状态填成正常交易。

```text
trade_date,security_id,is_st,suspended,pre_close,up_limit,down_limit,float_shares,total_shares,adj_factor
```

```powershell
python scripts/run_tail_strength.py --root D:/行情 --pit D:/历史时点 --context-source D:/输入/context.csv --calendar D:/输入/calendar.txt --check-only --out outputs/inventory_2024
```

导入检查日期、唯一键、股本单位关系、价格上下限顺序、证券范围和状态值，生成逐日表、coverage.csv、source.sha256 和 calendar.txt。它不从现有总市值表反推总股本，也不能替代来源方的历史时点核验。输入长表必须与独立日历覆盖完全相同的日期。

预检从 ZIP 目录核对前置 21 日、信号期和至少一个后续退出日，包含跨年退出。缺包、日期遗漏、重复成员或缺分区时，程序写 inventory.json 并以状态码 2 退出。只做文件清点时，ready=true 仅表示必要文件存在。正式回测另行校验文件内容及后续顺延日期。不要复用预检输出目录。

原始行情、身份资料与实验输出保留在本地。复跑时应记录数据来源、权限、时点标签、当前提交和归档校验值。
