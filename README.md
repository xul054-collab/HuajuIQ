# HuajuIQ — 连锁零售经营智能分析系统

> **数据声明：本仓库只包含程序生成的模拟数据（SIMULATED）。经授权的真实数据仅在本地处理，从不提交到仓库，展示时一律脱敏。**

面向“直营 + 加盟”连锁零售企业的经营分析系统：多系统数据自动识别、清洗、对账入库，SQL 指标、交互看板、销量预测与分类、异常预警、AI 助手、按岗位的月度报告，并附 Power BI 报表。

## 在线体验

| 网站 | 地址 | 说明 |
|---|---|---|
| 演示版 | https://huajuiq-demo.streamlit.app | 打开就有数据（程序生成的模拟数据 + 虚构示例企业），可以浏览全部看板 |
| 试用版 | https://huajuiq-trial.streamlit.app | 注册账号或用访客模式，上传自己的门店 Excel 进行分析；账号连续 30 天未登录自动删除 |

> 两个网站部署在 Streamlit Community Cloud 的免费空间。仓库里的定时任务（`.github/workflows/keep_awake.yml`）每 4 小时用浏览器访问一次两个网站，防止它们因无人访问而休眠。
> 请不要在试用版上传含个人信息或未经授权的公司数据。

## 项目进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 模拟数据、清洗验证、SQLite、SQL 指标、测试 | ✅ 完成 |
| 1R | 真实数据接入：6 类系统导出、门店匹配、隐私过滤、三方对账 | ✅ 完成 |
| 2 | Streamlit + Plotly 看板（模拟/真实脱敏切换、隐藏金额） | ✅ 完成 |
| 3 | 数据能力清单（有什么数据分析什么）、销量预测、商品 ABC-XYZ、门店分群、会员分层 | ✅ 完成 |
| 3+ | 首页拖拽上传、按内容自动识别、重叠时间段以最新为准、上传记录与按岗位的月度历史报告（带版本） | ✅ 完成 |
| 4 | 异常检测：统计规则 + Isolation Forest，每条预警附证据、严重程度（高 / 中 / 低；Power BI 中显示为 High / Mid / Low）和核查建议 | ✅ 完成 |
| 5 | AI 助手：8 个受控分析工具，规则模式 + GPT 函数调用模式，带隐私控制 | ✅ 完成 |
| 6 | 数据仓库（星型模型 + 周/月/季期间维度）、14 个 SQL 业务查询、SQLite 与 PostgreSQL 结果逐个核对 | ✅ 完成 |
| 7 | Power BI 报表：4 页、48 个 DAX 度量值、周报/月报/季报切换、与 SQL 结果核对 | ✅ 完成 |
| 8 | 上线：演示版与试用版两个网站；账号注册、找回密码、访客模式；数据保存在云端 PostgreSQL（Neon） | ✅ 完成 |

目前共 157 项自动测试通过（`python -m pytest -q`）。

## 快速开始（Windows 11）

需要 Python 3.11 或更高版本。在项目文件夹打开 PowerShell：

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1          # 若提示禁止运行脚本，先执行：Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt

python -m src.pipeline              # 一条命令：生成模拟数据 → 清洗验证 → 建库
python -m src.metrics               # 示例：查看 2026 年 5 月 KPI 与环比
python -m pytest -v                 # 运行全部测试
```

macOS / Linux 把激活命令换成 `source .venv/bin/activate`，其余相同。

也可以分步运行：

```powershell
python -m src.generate_data         # 生成 data/synthetic/raw_export/*.csv（含故意加入的少量脏数据）
python -m src.clean_data            # 清洗 → data/processed/，报告 → outputs/data_quality_report.md
python -m src.load_database         # 导入 → database/huajuiq.db，并创建指标视图
```

## 演示模式与示例企业数据

演示包和公开网站的项目根目录有一个 `DEMO_MODE` 文件，此时：
- 第二个数据源变成 **“示例企业数据（虚构）”**：由 `src/sample_company.py` 生成，格式与公司系统导出的 Excel 完全一致
  （3 家直营店 + 8 家加盟店，2026 年 6–8 月），所有功能（对账、分群、历史报告等）都可以完整演示；
- `samples/可上传的9月示例文件/` 可以拖进首页的上传框，现场演示“新数据 → 自动识别 → 新月份报告 → 自动发现‘收入增长、利润下降’”；
- 公开网站还有一个 `PUBLIC_SITE` 文件：所有访客共用一台服务器，因此关闭上传。

准备演示数据：`python -m src.demo_setup`（看板第一次启动时也会自动执行）。本地完整版不要放这两个文件。

## 看板

```powershell
streamlit run app.py
```

浏览器会自动打开 http://localhost:8501 。左侧边栏可以切换页面和数据来源：

| 页面 | 内容 |
|---|---|
| 经营概览 | KPI、月度收入与利润、直营每日收银趋势、加盟批发 |
| 门店分析 | 门店排名、人工/租金占比、单店趋势、加盟店进货对比、盈亏平衡模拟器 |
| 商品与品类 | 品类结构、门店 vs 外卖、重点商品、损耗率 |
| 预测与分类 | 未来 7 天门店销量预测（与简单方法对比、时间顺序回测）、商品 ABC-XYZ、门店分群、会员分层 |
| 对账与数据质量 | 三方收入对账、成本对账、库存恒等式、质量报告 |
| 历史报告 | 按岗位（管理层 / 店长 / 财务 / 采购与供应链）、门店、月份查看存档报告和历史版本；跨月对比；下载 |
| 数据管理 | 识别到的数据（财务/门店/供应链）、每个分析功能是否可用、缺什么数据 |
| 异常预警 | 统计规则 + Isolation Forest；每条预警有证据、严重程度、建议核查；模拟数据上检验注入异常的识别率 |
| AI 助手 | 用中文提问；助手调用分析工具取数后回答（规则模式 / GPT 模式），可展开“查看依据” |
| SQL 分析 | 14 个业务问题，每个一段 SQL（问题、用到的技巧、SQL、结果）；下载 Power BI 数据 |

**上传数据**：在“经营概览”页顶部展开“📂 上传数据”，把 Excel 拖进去，点“开始分析”。
系统按文件内容识别类型（文件名随意），自动清洗入库、生成各岗位月度报告，并记住每次上传。

选择“真实数据（脱敏）”时，门店一律显示代号；打开“隐藏金额”后，所有金额换算为指数（首月直营门店收银总额 = 100），
同时隐藏销量重量和小票数，只保留比率和相对大小，适合对外展示。关闭命令行窗口或按 Ctrl+C 即可停止看板。

## 在线网站

- **演示版**（https://huajuiq-demo.streamlit.app ，入口 `app.py`）：打开就有数据（模拟数据 + 虚构示例企业），体验全部看板。
- **试用版**（https://huajuiq-trial.streamlit.app ，入口 `trial_app.py`）：注册账号后上传自己的门店 Excel；账号和数据保存在云端数据库，连续 30 天未登录自动删除。

两个网站来自同一个仓库，只是入口文件和网站设置（Secrets）不同，部署方法见 [docs/deploy.md](docs/deploy.md)。

## SQL、数据仓库、PostgreSQL 与 Power BI

```
业务库（按来源系统）           分析数据仓库（星型模型）                 使用
huajuiq.db / huajuiq_real.db → dim_date / dim_store / dim_product   → sql/ 14 个业务查询（SQLite、PostgreSQL 通用）
                               dim_period + bridge_period_date      （周报 / 月报 / 季报）
                               fact_sales / fact_store_day          → PostgreSQL（schema huajuiq）
                               fact_store_month / fact_member_month → Power BI（CSV 或直连 PostgreSQL）
                               fact_alert / fact_forecast           → 看板“SQL 分析”页
```

```powershell
python -m src.warehouse --source sim          # 生成数据仓库：SQLite + CSV + PostgreSQL 脚本
python -m src.sql_library --source sim        # 运行 14 个查询，结果写到 outputs\warehouse\sim\sql_results.md
```

- **表结构只定义一次**（`src/warehouse.py` 的 `TABLES`），SQLite 和 PostgreSQL 的建表语句都由它生成，主键、外键、索引齐全。
- **SQL 查询**（`sql/`）：月度 KPI 与环比（LAG）、门店排名与占比（RANK、SUM OVER）、收入增长利润下降、
  利润桥拆解、周几效应、7 日移动平均（滑动窗口）、商品帕累托 ABC（累计占比）、品类×渠道透视、
  会员留存 Cohort、RFM 分层（CUME_DIST）、费用率与同月门店对比、预警汇总、预测与上周对比、
  周报 / 月报 / 季报环比（期间维度 + 桥表，LAG 按期间类型分区）。
  每个查询都有测试，用 pandas 或数学关系核对结果；ABC 分类和 Python 版结果完全一致。
- **SQLite 与 PostgreSQL 结果逐个数值核对一致**：模拟数据 12/12、示例企业原始金额与脱敏版各 13/13
  （按数据跳过的查询：模拟数据没有会员，示例企业没有预测）。
  过程中处理的跨数据库差异：空值排序位置不同、NTILE 对并列值分组不确定、金额定点小数精度、
  ORDER BY 里不能用别名做运算。
- **金额类型**：PostgreSQL 用 `NUMERIC(24,10)`（脱敏后的指数值很小，2 位小数会被四舍五入掉）。

**PostgreSQL**（本机安装 PostgreSQL，或用免费的云数据库，例如 Neon、Supabase）：

```powershell
pip install "psycopg[binary]"
python -m src.warehouse --source sim --postgres "postgresql://用户:密码@localhost:5432/huajuiq"
python -m src.sql_library --source sim --postgres "postgresql://用户:密码@localhost:5432/huajuiq"
```

第二行把数据仓库写入 PostgreSQL；第三行在 PostgreSQL 上运行全部查询，并和 SQLite 的结果逐个核对。
不想装 Python 驱动也可以用 `psql`：运行 `outputs\warehouse\sim\postgres\` 里的 `01_schema.sql` 和 `02_load.sql`。

**Power BI**：见 [`powerbi/README.md`](powerbi/README.md)——参数化导入（Power Query）、星型模型关系、
日期表、周/月/季期间表、48 个 DAX 度量值（时间智能、上期对比、利润桥、RANKX、帕累托 ABC、会员留存）、4 页报表设计、
和 SQL 结果的核对表、PL-300 技能对应。真实数据导出时默认金额指数化、品牌名换成“品牌”。

## AI 助手（规则模式 + GPT 模式）

助手只能通过 8 个**工具**拿数据（`src/agent/tools.py`）：经营概况、门店排名、利润变化拆解、异常预警、
销量预测、商品 ABC-XYZ、多系统对账、数据范围。每个工具返回“结论 + 数据表 + 数据来源”，回答里的数字都来自工具。

- **规则模式**（默认，不需要 API）：`src/agent/router.py` 按关键词识别意图、月份、门店、指标，调用工具并拼成回答。
- **GPT 模式**：`src/agent/llm.py` 使用 OpenAI Responses API 的函数调用。GPT 决定调用哪些工具，本地执行后只把汇总结果发回，
  GPT 再组织语言。出错、没有密钥或超过调用上限时，自动退回规则模式。

启用 GPT：把 `.env.example` 复制为 `.env`，填入 `OPENAI_API_KEY`，重启网站。

```powershell
Copy-Item .env.example .env
notepad .env
```

隐私设计：密钥只存在本地 `.env`（不上传、不打包）；真实公司数据默认不发给 GPT（需公司同意后设置 `HUAJUIQ_AI_ALLOW_REAL=1`），
即使允许，发送时金额也一律指数化，只发门店别名和按月汇总；公开网站关闭 GPT。测试用假的接口，不联网、不花钱。

## 三种发布版本

| 版本 | 标记文件 | 打开时 | 上传 | GPT |
|---|---|---|---|---|
| 演示版（朋友电脑） | `DEMO_MODE` | 模拟数据 + 虚构示例企业 | 可以 | 有 `.env` 才可用 |
| 公开网站版 | `DEMO_MODE` + `PUBLIC_SITE` | 模拟数据 + 虚构示例企业 | 关闭 | 关闭 |
| 空白上传版网站 | `UPLOAD_ONLY` | 登录 / 注册 / 访客模式；没有任何数据，可下载虚构示例文件 | 可以，数据跟账号或访客空间保存 | 关闭 |

空白上传版的账号与隔离（`src/accounts.py`、`src/sessions.py`、`config.py`）：密码用 scrypt 加随机盐哈希保存，
连续输错 5 次锁定 10 分钟；忘记密码用注册时给出的**恢复码**重设（恢复码同样只存哈希，用过即作废并换新）；
**访客模式**不用注册：临时空间（退出立即清除，3 小时不用自动清除，可下载“数据包”备份、以后上传恢复），
或在自己电脑上运行时保存到指定的本地文件夹（`HUAJUIQ_ALLOW_LOCAL_FOLDER=1`，服务器上不要开启）；每个账号的数据放在 `userdata/users/<随机ID>/`（上传文件、数据库、报告、上传记录），
登录后所有读写都指向这个文件夹，看板缓存按“文件路径 + 修改时间”区分，不会串到别的账号；退出后数据保留，
下次登录还在；用户可以修改密码、删除自己的数据或注销账号。部署到服务器时，`HUAJUIQ_DATA_ROOT` 要指向
重启后不会清空的磁盘。没有直营门店登记表时，
系统从经营报表表头（或收银流水）自动识别门店，并一律显示代号。只上传部分数据时，各页面只显示能分析的部分，
并说明还缺哪份数据。

## 真实数据（仅限本地）

1. 在看板首页拖入 Excel；或者直接把文件放进 `data/raw/`（可以放在子文件夹里），并准备 `data/raw/direct_stores.csv`（直营门店登记表）
2. 用命令行时运行 `python -m src.real.build_real_db`（同时会生成月度报告）
3. 查看 `outputs/real/data_quality_report.md` 和 `outputs/real/reconciliation_report.md`

第一次运行要读取大文件，需要几分钟；之后文件没变就直接用缓存，几秒钟完成。详见 `docs/real_data_guide.md`。

## 数据流

```
generate_data.py ──► data/synthetic/raw_export/*.csv   （模拟“系统导出”，含脏数据）
                         │
clean_data.py ──────────►├─ data/processed/*.csv         （标准化后的干净数据）
                         ├─ outputs/data_quality_report.md
                         └─ outputs/quarantine/          （缺失必填字段的行，隔离而不填 0）
                         │
load_database.py ───────► database/huajuiq.db            （schema.sql 约束 + views.sql 指标视图）
                         │
metrics.py ─────────────► 只读、参数化的指标函数（看板和 AI Agent 的数据入口）
```

## 项目结构

```
config.py                 路径、随机种子(42)、日期范围、数据来源标签
database/schema.sql       7 张表 + metadata，主键/外键/CHECK 约束
database/views.sql        v_store_monthly / v_company_monthly / v_product_monthly / v_inventory_waste_monthly
src/generate_data.py      模拟数据生成（含 5 个人工注入的经营异常）
src/clean_data.py         清洗 + 27 项数据质量检查
src/load_database.py      建库导入
src/metrics.py            指标查询接口
src/pipeline.py           一键重建
src/dashboard_data.py     看板数据层（只读查询、金额指数化）
src/capabilities.py       数据能力清单：有哪些数据 → 哪些分析功能可用
src/forecast.py           门店日销量预测（直接多步、无时间泄漏、与基准对比）
src/segmentation.py       商品 ABC-XYZ、门店 K-Means 分群、会员 RFM 分层
src/real/detect.py        按文件内容识别数据类型
src/uploads.py            处理首页上传：保存、识别、去重、入库、生成报告
src/reports.py            按岗位的月度报告（内部版 + 脱敏版）
src/history.py            “记忆”：上传记录、报告版本（本地 data/raw/history.db）
src/dashboard_ui.py       看板公用组件（侧边栏、配色、图表样式）
src/anomaly.py            异常检测：统计规则 + Isolation Forest，注入异常检验
src/agent/tools.py        AI 助手工具层（8 个工具 + JSON Schema）
src/agent/router.py       AI 助手规则模式（意图识别、参数解析）
src/agent/llm.py          AI 助手 GPT 模式（Responses API 函数调用、退回规则、隐私控制）
src/accounts.py           空白上传版：注册、登录（scrypt 哈希、错误锁定）、账号数据文件夹
src/sessions.py           空白上传版：登录 / 注册 / 找回密码 / 访客模式页面，账号设置与数据包侧边栏
src/warehouse.py          分析数据仓库（星型模型）：SQLite / CSV / PostgreSQL 输出，脱敏
src/sql_library.py        运行 sql/ 里的业务查询，生成结果报告，与 PostgreSQL 核对
src/powerbi_kit.py        生成 powerbi/ 里的 Power Query 代码、DAX 度量值、主题
sql/                      14 个业务分析 SQL（SQLite 与 PostgreSQL 通用）
powerbi/                  Power BI 搭建指南、导入代码、DAX、主题、模型关系
src/guest.py              访客模式：临时空间（过期清理）、本电脑文件夹、数据包导出与安全恢复
.env.example              GPT 设置模板（复制为 .env 后填写，.env 不会上传）
app.py                    看板入口（左侧菜单；演示版网站也用它）
trial_app.py              试用版网站入口（打开上传分析模式后运行 app.py）
src/store.py              试用版账号与数据包的存储（本地 SQLite 或云端 PostgreSQL）
src/persist.py            试用版：登录后恢复、改动后保存数据包，清理 30 天未登录的账号
pages/                    看板各页面
tests/                    小样本手工核算、重复计数、数据质量、异常、安全测试
docs/data_dictionary.md   数据字典与指标口径
docs/phase1_summary.md    第一阶段说明（给开发者本人的学习笔记）
docs/real_data_guide.md   真实数据接入：文件规则、清洗原因、隐私、对账方法
src/real/                 真实数据：loaders.py 读取、stores.py 门店匹配、reconcile.py 对账、build_real_db.py 主流程
database/schema_real.sql  真实数据库结构（直营零售 + 加盟批发两条业务线）
```

## 模拟数据概况

- 5 家门店 × 10 个牛肉 SKU × 365 天（2025-07-01 ～ 2026-06-30），随机种子 42
- 约 3.7 万条销售、1.8 万条采购、1.8 万条每日库存记录
- 包含星期效应、冬季火锅季、春节前备货高峰、日常促销、退货、缺货、门店间调拨、月末盘点差异
- 门店D（S04）被设计为亏损的新店
- 人工注入的异常见 `data/synthetic/injected_anomalies.csv`（后续异常检测的“标准答案”）

## 指标口径（摘要）

- 毛利润 = 净销售收入 − 销售成本（移动加权平均法）
- 经营利润（系统分析口径）= 毛利润 − 经营费用（房租、人工、水电、营销、库存报损）
- 损耗率 = 报损数量 / (期初 + 入库 + 调入)，单位 kg
- 上期为 0 或负数时不计算百分比环比，只报告绝对变化

以上为管理分析口径，不替代正式审计会计报表。详见 `docs/data_dictionary.md`。

## 数据安全

- `data/raw/`、`database/*.db`、`.env` 已加入 `.gitignore`，真实数据和 API 密钥不进入仓库
- 发给 GPT 的只有工具汇总结果；真实数据需授权开关，且金额强制指数化
- `metrics.py` 使用只读连接和参数化 SQL，并校验所有输入
- 数据库 `metadata` 表记录数据来源，模拟与真实数据不混用
