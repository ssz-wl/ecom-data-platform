# 电商运营多源数据自动化与质量监控平台

把一家中小电商分散在业务库、第三方 API、运营网页里的数据，自动采集、清洗、校验、汇总，并产出每日报表与看板。
目标不只是"能跑通"，而是**每条指标都能追溯、每个异常都能被自动发现**。

> 阶段：第 5 周完成（自动日报 + Streamlit 看板 + AI 经营解读）
> 下一步：Linux 部署与文档收尾（第 6 周）

---

## 界面预览

**经营看板 · 数据质量页**（Streamlit，5 个页签 + 侧边栏筛选）

![看板-数据质量](docs/screenshots/dashboard-dq.png)

**GMV 日趋势**（近 90 天，双 11 那天出现约 3 倍脉冲）

![看板-趋势](docs/screenshots/dashboard-trend.png)

**Excel 日报**

| 概览 | 经营解读 |
|---|---|
| ![日报-概览](docs/screenshots/daily-report-overview.png) | ![日报-解读](docs/screenshots/daily-report-insight.png) |

---

## 目录结构

```
ecom-data-platform/
├── .env.example          # 配置模板，复制为 .env 后填写
├── requirements.txt
├── sql/
│   ├── 01_src_schema.sql # 模拟业务库建表 DDL（8 张表）
│   └── 02_dw_schema.sql  # 数仓 ODS 层 + ETL 元数据表
├── scripts/
│   ├── db.py             # 连接与配置（所有脚本共用）
│   ├── etl_config.py     # 抽取任务配置（一张表一条规格）
│   ├── setup_env.py      # 交互式生成 .env
│   ├── 00_init_src.py    # 建业务库 + 建表（幂等）
│   ├── 01_gen_seed_data.py  # 造数，约 31.5 万行
│   ├── 02_check_src.py   # 业务库数据自检
│   ├── 03_init_dw.py     # 建数仓库 + ODS 表（幂等）
│   ├── 04_extract_ods.py # 增量抽取到 ODS 层
│   ├── http_client.py    # 通用 HTTP 客户端：限流/重试/分页
│   ├── 05_collect_weather.py  # 气象 API 采集
│   ├── 06_scrape_books.py     # 网页解析采集
│   ├── 07_build_dwd.py        # DWD 清洗 + 明细宽表
│   ├── 08_build_ads.py        # ADS 指标汇总
│   ├── 09_dq_check.py         # 数据质量检查 + 报告 + 告警
│   ├── dq_rules.py            # 15 条质量规则配置
│   ├── 10_run_pipeline.py     # 流水线编排（依赖/日志/失败中断）
│   ├── 11_scheduler.py        # 定时调度（APScheduler）
│   ├── ai_insight.py          # 指标快照 + 大模型解读（含降级）
│   ├── 12_daily_report.py     # 生成 Excel 日报
│   └── 13_dashboard.py        # Streamlit 看板
├── docs/
│   └── metric_dict.md    # 指标口径字典
└── data/preview/         # 造数预览 CSV（不进 Git）
```

---

## 快速开始

```powershell
# 1. 生成配置（会提示输入 MySQL 密码，输入时不回显）
.\.venv\Scripts\python.exe scripts\setup_env.py

# 2. 建库建表
.\.venv\Scripts\python.exe scripts\00_init_src.py

# 3. 造数（约 1–2 分钟，31.5 万行）
.\.venv\Scripts\python.exe scripts\01_gen_seed_data.py --reset

# 4. 自检
.\.venv\Scripts\python.exe scripts\02_check_src.py
```

> 若在 PowerShell 里中文显示成乱码，先执行 `chcp 65001`，或用 PyCharm 内置终端运行。

想先看数据长什么样、不落库：

```powershell
.\.venv\Scripts\python.exe scripts\01_gen_seed_data.py --dry-run
```

---

## 业务库表结构（ecom_src）

| 表 | 行数 | 说明 | 关键字段 |
|---|---|---|---|
| `categories` | 50 | 商品类目，两级（10 一级 / 40 二级） | `parent_id`、`level` |
| `products` | 2,000 | 商品，含成本价与销售价 | `cost_price`、`sale_price`、`status` |
| `users` | 20,000 | 用户，含注册时间与会员等级 | `register_time`、`city` |
| `channels` | 10 | 渠道，分 search/ads/social/direct 四类 | `channel_type` |
| `orders` | ~105,000 | 订单主表，含状态与金额 | `order_status`、`pay_amount`、`paid_at` |
| `order_items` | ~181,000 | 订单明细，金额 = 数量 × 单价 | `quantity`、`unit_price`、`amount` |
| `refunds` | ~3,700 | 退款单 | `refund_amount`、`refund_status` |
| `ad_spend` | ~2,600 | 按日按渠道的广告投放 | `stat_date`、`cost`、`clicks` |

订单状态：`1` 待付款 / `2` 待发货 / `3` 已发货 / `4` 已完成 / `5` 已取消 / `6` 退款中

---

## 造数的设计意图（面试可讲）

1. **随机种子固定为 42**：任何机器、任何时间跑出来的数据完全一致，问题可复现。
2. **订单量带业务规律**：周末 +28%、周五 +10%、一年内线性增长 35%、618/双11/双12 大促脉冲、每月 1 号小高峰。这样后面做环比、同比、异常检测才有真实信号，而不是一条直线。
3. **刻意注入 11 类脏数据**：这是第 4 周质量模块的靶子。

| # | 脏数据类型 | 位置 |
|---|---|---|
| 1 | 明细金额为负 | `order_items` |
| 2 | 实付金额 > 商品总额 | `orders` |
| 3 | 城市为空 | `users` |
| 4 | 孤儿明细（订单号不存在） | `order_items` |
| 5 | 退款金额 > 订单实付 | `refunds` |
| 6 | 非法订单状态值 9 | `orders` |
| 7 | 成本价 > 销售价 | `products` |
| 8 | 下单时间早于业务起始日 | `orders` |
| 9 | 曝光为 0 但点击 > 0 | `ad_spend` |
| 10 | 类目父节点不存在 | `categories` |
| 11 | 已完成订单缺支付时间 | `orders` |

> 面试时这套东西的价值在于：你能说清"我知道数据会怎么脏，也知道怎么自动发现"，而不是"我做了个报表"。

---

## 环境说明

- Python 3.12.8（虚拟环境 `.venv`）
- MySQL 8.0.27，**端口 3305**（本机安装时改过，非默认 3306）
- 依赖见 `requirements.txt`

配置与代码分离：端口、账号、库名全部走 `.env`，换到 Linux 服务器只改配置，代码不动。

---

## 第 2 周：ODS 层与增量抽取

```powershell
.\.venv\Scripts\python.exe scripts\03_init_dw.py          # 建 ecom_dw + ODS 表
.\.venv\Scripts\python.exe scripts\04_extract_ods.py      # 增量抽取
.\.venv\Scripts\python.exe scripts\04_extract_ods.py --dry-run   # 只看 SQL 不写库
.\.venv\Scripts\python.exe scripts\04_extract_ods.py --tables orders --full
```

### 三种抽取模式

| 模式 | 适用场景 | 本项目的表 | 代价 |
|---|---|---|---|
| `full` | 小维度表（几万行内），简单可靠 | categories、channels、products、users | 每次全量重读 |
| `incr_time` | 会更新的事实表，需源表有 `updated_at` | orders、refunds | 依赖源表有更新时间字段 |
| `incr_id` | 只追加不修改的表，成本最低 | order_items、ad_spend | 无法捕获历史行修改 |

### 三个关键机制

**1. 水位表 `etl_watermark`**：记录每张表上次抽到哪个游标值，下次从那里继续。首次运行没有水位，自动退化为全量。

**2. 回刷窗口 lookback**：按时间增量时，查询起点 = 水位 − 3 天。原因很实际——订单可能在下单两天后才改状态，如果只按 `created_at > 水位` 抽，这条变更永远进不来。代价是每次多读 3 天数据，通过 `ON DUPLICATE KEY UPDATE` 覆盖，不影响结果。

**3. 幂等写入**：`INSERT ... ON DUPLICATE KEY UPDATE`，同一批数据重跑一百次，ODS 行数不变。这是"任务失败可以无脑重跑"的前提。

### 实测结果

| 场景 | 结果 |
|---|---|
| 首次全量 8 张表 | 315,513 行，14.2 秒 |
| 第二次运行 | 仅 orders 197 行、refunds 10 行（回刷窗口），其余无新增，1.3 秒 |
| 连续跑三次 | ODS 行数不变，验证幂等 |
| 源表改 5 条订单且更新时间**早于水位 1 天** | 仍被抽出并覆盖，验证回刷窗口 |

### ETL 元数据表

- `etl_job_log`：每次运行一行，记录批次号、读取/写入行数、耗时、状态、失败原因
- `etl_watermark`：每张表一行，记录游标列与当前水位

> 面试可讲：为什么不用 `REPLACE INTO`（会删行重建，丢失自增与触发器语义）、为什么 `full` 模式不能用在事实表、水位推进失败怎么办。

### 外部数据源（API + 网页）

| 脚本 | 数据源 | 写入 | 实测结果 |
|---|---|---|---|
| `05_collect_weather.py` | open-meteo 公开气象 API（免费、无需 key） | `ods_weather` | 20 城 × 372 天 = **7,440 行**，40 次请求全成功，31.7s |
| `06_scrape_books.py` | books.toscrape.com（公开爬虫练习站） | `ods_book_price` | 50 页 × 20 = **1,000 行**，21s |

两者共用 `http_client.py`，它把采集里最烦的部分统一收了：

- **限流**：最小请求间隔（天气 0.6s、抓书 0.4s），防止把对方打挂
- **超时 + 重试**：最多 3 次，指数退避 1s → 2s → 4s 并加随机抖动
- **分页**：`paginate()` 支持 `page/size` 和 `page-only` 两种风格
- **请求日志**：每次请求（含失败重试）都写一行 `etl_fetch_log`，事后能查"当时到底报了什么错"

失败兜底的实测：故意多抓一页（第 51 页不存在），重试 3 次后跳过，**前 50 页 1,000 条照常入库**，不会因为一个 404 把整批数据丢掉。

> 踩坑记录：最初用**标题哈希**做主键，1000 条只入库 999 行——站内有两本同名书
> `The Star-Touched Queen`。改用**商品 URL** 哈希后恢复 1000 行。
> 这就是"业务主键"和"技术主键"的区别，面试常问。

### 三层数据流

```
ecom_src（业务库）──┐
open-meteo API ─────┼──▶ ODS 贴源层（31.9 万行）──▶ DWD 明细宽表（18.2 万行）──▶ ADS 指标表（4 张）
books.toscrape ─────┘       原样落地                 清洗 + 关联 + 剔除           直接给报表用
```

### DWD：只放可信数据

5 条剔除规则，脏数据全部进 `dwd_bad_records` 留痕：

| 规则 | 条数 |
|---|---|
| 明细金额非正 | 5 |
| 订单状态非法 | 5 |
| 孤儿明细（订单不存在） | 3 |
| 实付金额大于商品总额 | 3 |
| 下单时间早于业务起始日 | 2 |
| **合计** | **18** |

明细 181,667 → 181,644 行，订单 105,719 → 105,707 个。

### ADS：4 张指标表

| 表 | 行数 | 回答什么问题 |
|---|---|---|
| `ads_daily_gmv` | 365 | 每天生意好不好（GMV/订单/客单价/退款率/环比/周同比） |
| `ads_channel_daily` | 3,603 | 钱花在哪个渠道值（ROI） |
| `ads_category_daily` | 4,014 | 哪个品类在卖 |
| `ads_city_weather_daily` | 7,299 | 天气对订单有没有影响 |

累计 GMV ≈ £2,096 万，成交订单 73,938 笔。

### ⚠️ 最容易踩的坑：GMV 重复计算

`dwd_order_detail` 一行一个商品，一单多行，每行都带同一个 `order_pay_amount`。
直接 `SUM(order_pay_amount)` 会把同一笔钱重复算 2~4 次。

**正确写法**：先 `SELECT DISTINCT order_id, order_pay_amount` 到订单粒度，再求和。
这个错误在真实项目里非常常见，面试也爱问。

### 口径字典

[docs/metric_dict.md](docs/metric_dict.md) 定义了 10 个核心指标的计算方式，
并明确了几处容易扯皮的决策：取消订单算不算、退款归到哪一天、商品金额与成交金额的区别。

### 质量规则引擎（15 条）

规则写在 [scripts/dq_rules.py](scripts/dq_rules.py)，执行器在 [scripts/09_dq_check.py](scripts/09_dq_check.py)。
每条规则是一段 SQL，必须返回 `(total_rows, failed_rows, metric_value)`，判定逻辑统一，加规则不用改代码。

| 类别 | 规则数 | 例子 |
|---|---|---|
| 唯一性 | 2 | 订单/明细主键唯一 |
| 非空 | 1 | 用户城市非空率 |
| 业务规则 | 8 | 金额为正、状态合法、退款不超额、成本不高于售价 |
| 一致性 | 1 | 订单总额 = 明细金额之和 |
| 时效 | 2 | 数据不滞后 2 天、ADS 近 30 天无缺口 |
| 波动 | 1 | GMV 日环比异常 |

**severity 两级**：`ERROR` 阻断（结构性错误，流水线返回失败），`WARN` 提示（脏数据，记录不阻断）。

### 实测结果

```
通过 5/15，阻断级失败 1，提示级 9
```

9 条 WARN 命中的正是第 1 周刻意注入的脏数据（10 条空城市、5 条负金额、5 条非法状态、
3 条退款超额、3 条成本倒挂、1 条类目孤儿、2 条点击超曝光、3 条缺支付时间），
数字与造数脚本完全对得上——说明规则写得准，不是摆设。

`DQ012`（金额勾稽）是 ERROR 级：负金额明细让 5 个订单的"总额 ≠ 明细合计"，
规则按设计拦截并触发告警。**这不是 bug，是质量门禁在工作**。

### 流水线与调度

```
04 抽取 ──▶ 07 DWD ──▶ 08 ADS ──▶ 09 质量检查
   ↑                                  ↓
   └────── 11 调度器（每天 02:30）──────┘
```

- **顺序依赖**：关键步骤失败即中断，不会拿着半截数据往下跑
- **可观测**：每步耗时、状态、输出落 `etl_pipeline_log`，原始输出写 `logs/pipeline_<run_id>.log`
- **可重跑**：任意一步可单独执行（`--only 07,08`）
- **告警**：ERROR 级不通过时推送。配了 `DQ_ALERT_WEBHOOK` 环境变量走企业微信/钉钉，
  没配就写 `logs/alerts.log`

实测全流程 **26.9 秒**（31.9 万行抽取 + 18.2 万行清洗 + 4 张指标表 + 15 条规则）。

### 报告产物

每次检查生成 `reports/dq_report_<批次>.md`，可直接发给业务方：

| 规则 | 名称 | 级别 | 结果 | 总行数 | 异常行数 |
|---|---|---|---|---|---|
| DQ001 | 订单主键唯一 | ERROR | ✅ 通过 | 105,719 | 0 |
| DQ012 | 明细合计与订单总额一致 | ERROR | ❌ 不通过 | 105,719 | 5 |

### 交付物一：Excel 日报

```powershell
.\.venv\Scripts\python.exe scripts\12_daily_report.py
```

生成 `reports/daily_report_<日期>.xlsx`，7 个 sheet：

| Sheet | 内容 |
|---|---|
| 概览 | GMV、订单、客单价、退款率、环比、周同比、TOP 品类、最优渠道 |
| 经营解读 | 4~5 条结论与建议（AI 或模板生成） |
| 近30天趋势 | 每日指标明细 |
| 渠道 | 近 7 天各渠道 GMV、投放、ROI |
| 品类 | 近 7 天品类排行 |
| 天气 | 近 30 天天气与日均订单 |
| 数据质量 | 最新一批 15 条规则结果 |

表头有配色、列宽自适应、数字带千分位和百分比格式，可以直接发给运营。

### 交付物二：Streamlit 看板

```powershell
.\.venv\Scripts\python.exe -m streamlit run scripts/13_dashboard.py
# http://localhost:8501
```

5 个页签：趋势 / 渠道 / 品类 / 天气 / 数据质量，带侧边栏时间筛选（近 30 天 / 90 天 / 全部）。
查询走 `@st.cache_data(ttl=300)`，5 分钟内重复访问不重复打库。

### 交付物三：AI 经营解读

```powershell
$env:DEEPSEEK_API_KEY = "sk-xxxx"          # 配了就走大模型
.\.venv\Scripts\python.exe scripts\12_daily_report.py
```

**核心原则：数字由 SQL 算好，模型只负责"说"，不负责"算"。**

具体做法是把当日指标打包成 JSON 直接喂给模型，system prompt 里明确要求
"只使用给定数字，不得自行计算或编造"。这样既避免模型算错，也避免它编数字。

**降级策略**：没有 API Key 或调用失败时，自动回落到规则模板，保证离线也能生成日报。
实测输出：

```
- 当日 GMV 58,796，低于近 7 日均值 6.6%。
- 周同比 -28.8%，订单 200 笔，客单价 294。
- 图书文娱是当日第一大品类，贡献 9,113。
- 建议向「微信私域」倾斜预算（ROI 18.28），直通车 ROI 仅 1.83。
- 注意：有 1 条阻断级数据质量问题，相关指标需复核。
```

> 面试可讲：为什么不让模型直接连数据库跑 SQL（安全、可复现、口径可控），
> 以及为什么要有降级方案（外部依赖不能成为单点故障）。

---

## 后续计划

- [x] 第 2 周：增量抽取（水位表 + 回刷窗口 + 幂等 upsert）→ `ecom_dw.ods_*`
- [x] 第 2 周：API 采集（限流/重试/日志）+ 网页解析（翻页/容错）
- [x] 第 3 周：DWD/ADS 分层建模 + 指标口径字典
- [x] 第 4 周：15 条质量规则 + 流水线编排 + 定时调度 + 告警
- [x] 第 5 周：Excel 日报 + Streamlit 看板 + AI 经营解读
- [ ] 第 4 周：数据质量规则 + 调度 + 告警
- [ ] 第 5 周：自动日报 + Streamlit 看板 + DeepSeek 经营解读
- [ ] 第 6 周：Linux 部署 + 文档 + 简历包装
