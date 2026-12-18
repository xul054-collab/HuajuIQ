# HuajuIQ · Power BI 报表搭建指南

用项目生成的**星型模型数据仓库**，在 Power BI Desktop 里搭一份 4 页的经营分析报表。
全程按 PL-300（Power BI Data Analyst）考试的技能顺序：**获取和清洗数据 → 建模 → DAX → 可视化 → 发布**。

> **对外展示用哪份数据？** 作品集截图请用 **模拟数据** 或 **示例企业数据（虚构）**。
> 真实公司数据只在本机分析；导出时默认金额指数化、品牌名换成“品牌”，门店只显示代号。

本文件夹里的文件：

| 文件 | 用途 |
|---|---|
| `power_query.m` | 每张表的导入代码（Power Query / M 语言），类型都已设好 |
| `measures.dax` | 全部 DAX 度量值和 2 个计算列（方便阅读） |
| `measures.tmdl` | 同样的度量值，带数字格式和显示文件夹：在 TMDL 视图里一次性粘贴应用 |
| `huajuiq_theme.json` | 主题配色（和网站看板一致） |
| `relationships.md` | 模型关系清单 |

---

## 第 0 步：准备数据（PowerShell，在项目文件夹里）

```
python -m src.warehouse --source sim
python -m src.sql_library --source sim
```

第一行生成数据仓库，CSV 在 `outputs\warehouse\sim\csv\`；第二行把 14 个 SQL 查询的结果写到
`outputs\warehouse\sim\sql_results.md`，后面用来**核对 Power BI 的数字**。

想用虚构的示例企业（有会员数据，可以做会员页）：用演示版运行 `python -m src.warehouse --source real`。

## 第 1 步：导入数据（Power Query）

1. 打开 Power BI Desktop → **主页 → 转换数据**，进入 Power Query 编辑器。
2. **新建参数**：主页 → 管理参数 → 新建参数。名称 `DataFolder`，类型“文本”，
   当前值填 CSV 文件夹的完整路径，例如 `C:\Users\你的用户名\PycharmProjects\HuajuIQ\outputs\warehouse\sim\csv`（末尾不要带 `\`）。
3. 为每张表：**新建源 → 空查询 → 高级编辑器**，把 `power_query.m` 里对应那段 `let … in` 粘贴进去，
   确定后把查询名称改成表名（例如 `fact_sales`）。一共 11 张表。
4. **关闭并应用**。

> 为什么不用“获取数据 → 文本/CSV”一个个点？用参数 + 代码，换一份数据只要改 `DataFolder` 一处；
> 类型也一次设对（日期是日期、金额是小数），这是 PL-300 “准备数据”部分的考点。

**也可以直接连 PostgreSQL**：获取数据 → PostgreSQL 数据库 → 服务器 `localhost`、数据库 `huajuiq`，
选中 `huajuiq` 架构下的 11 张表（见项目 README 的 PostgreSQL 一节）。

## 第 2 步：建模

1. 左侧 **模型视图**，按 `relationships.md` 检查关系：Power BI 通常会自动识别一部分，缺的用拖拽补上。
   全部是**多对一、单向**（维度表筛选事实表），只有一个例外：
   `bridge_period_date[date_key] → dim_date[date_key]` 设为**双向**，这样选中一期（周 / 月 / 季）就能筛选到日期。
2. 选中 `dim_date` → 表工具 → **标记为日期表**，日期列选 `date_key`。（时间智能函数 DATEADD、TOTALYTD 需要这一步）
3. 把事实表里的键列（`store_key`、`product_key`、`date_key`、`month_date`）**在报表视图中隐藏**，
   做图时只用维度表的字段，避免用错。
4. 按列排序：`dim_date[month_key]` → `month_index`；`dim_period[period_key]` → `period_seq`；
   `fact_alert[severity]` → `severity_rank`（High / Mid / Low 按严重程度排，而不是按字母）。

这就是**星型模型**：中间是事实表（发生了多少），四周是维度表（谁、什么、什么时候）。
`fact_store_month` 是月粒度、`fact_sales` 是日粒度，它们通过共同的 `dim_date`、`dim_store` 放在同一张图里比较。

## 第 3 步：DAX 度量值

1. 主页 → **输入数据** → 表名填 `_度量值` → 加载（建一张只放度量值的空表，度量值好找）。
2. 左侧 **TMDL 视图** → 把 `measures.tmdl` 全部粘贴进去 → **应用**。全部度量值一次建好，
   百分比 / 千分位格式和显示文件夹（0 报告期间、1 销售 … 5 预测与预警）都已设好。
   （也可以手动：选中 `_度量值` → 新建度量值，把 `measures.dax` 里每一段逐个粘贴。）
3. 有会员数据时，在 `fact_member_month` 上 **新建列**，粘贴 `measures.dax` 末尾的 2 个计算列：`首次消费月`、`第几个月`。

几个值得在面试里讲的写法：

| 度量值 | 讲什么 |
|---|---|
| `客单价` | 不能从商品粒度加总，用门店日汇总表的“销售额 ÷ 小票数”——**粒度**问题 |
| `收入 上期`、`收入 环比` | 周报 / 月报 / 季报通用的“上期”：选了一期就取同类型序号 − 1，否则用 `DATEADD` 取上个月 |
| `收入`（周报为空） | 经营报表是月度的，拆不到周：周报下显示空值，而不是一个错误的数 |
| `利润桥 …` 三个 | 利润变化 = 收入影响 + 毛利率影响 + 费用影响，三项相加正好等于利润变化 |
| `ABC分类` | 用 `FILTER + SUMX` 求累计占比，规则和 SQL（`sql/07`）、Python 版完全一致 |
| `门店利润排名` | `RANKX + ALLSELECTED`，切片器筛选后排名跟着变 |
| `留存率` | `CALCULATE` 里对同一列加筛选条件，会**替换**矩阵上的筛选——筛选上下文的经典用法 |

## 第 4 步：报表页面

先 **视图 → 主题 → 浏览主题**，导入 `huajuiq_theme.json`。

**报告期间切片器（周报 / 月报 / 季报）**：第 1、2 页顶部放两个切片器，都设成**单选**：
`dim_period[period_type]`（报告类型）和 `dim_period[period_key]`（期间，下拉）。先选类型，期间列表只剩这一类。
用 **视图 → 同步切片器** 让第 2 页跟第 1 页联动。趋势图的 X 轴用 `dim_period[period_key]`，
并在 **格式 → 编辑交互** 里让“期间”切片器对趋势图“无”——趋势图显示这一类的所有期间，其他图只看选中的一期。

**第 1 页 经营概览**
- 卡片：当前期间、门店日销售额、门店日销售额 环比、收入、毛利率、经营利润、经营利润率；再放一张“损益提示”（周报时提示）
- 折线和簇状柱形图：X 轴 `dim_period[period_key]`，柱 = 门店日销售额，线 = 毛利率
- 表：期间、门店日销售额、环比、收入、收入 环比、毛利率、毛利率 变化、经营利润、收入增长利润下降

**第 2 页 门店分析**
- 条形图：经营利润率按门店（按值降序）
- 簇状柱形图：人工占比、房租占比按门店
- 表：门店、收入、经营利润、门店利润排名、利润变化和利润桥三项（本期 vs 上期，跟着期间切片器变）
- 折线图：销售额 7日移动平均，X 轴 `dim_date[date_key]`，图例 `dim_store[store_name]`

**第 3 页 商品与会员**
- 表：`dim_product[product_name]`、销售额、商品销售额占比、商品累计占比、ABC分类（按销售额降序），ABC分类加条件格式
- 条形图：`dim_product[category]` × 外卖占比
- （有会员数据时再加）矩阵：行 = `首次消费月`，列 = `第几个月`，值 = 留存率；条件格式“背景色”做成热力图

**第 4 页 预测与预警**
- 簇状柱形图：门店 × [最近7天实际]、[预测销售额]
- 卡片：预警数、高级预警数
- 表：`fact_alert` 的 severity、门店、类型、对象、证据、建议核查（按 severity 排序 = High → Mid → Low）
- 条件格式：severity 列 → 单元格元素 → **背景色** → 格式样式“字段值” → 选度量值 `预警颜色`
  （High 深红、Mid 橙色、Low 绿色），字体颜色设成白色

## 第 5 步：核对数字（最重要）

打开 `outputs\warehouse\sim\sql_results.md`，在 Power BI 里放一张表逐项对比：

| Power BI | 应该等于 SQL 结果 |
|---|---|
| 按 `month_key` 的 收入、毛利率、经营利润率 | `01_monthly_kpi_trend` 的 revenue、gross_margin、operating_margin |
| 最近一个月按门店的 经营利润、门店利润排名 | `02_store_ranking` 的 operating_profit、profit_rank |
| 利润桥 三项之和 | `04_profit_bridge` 的 profit_change |
| 商品的 ABC分类 | `07_product_pareto_abc` 的 abc_class |
| 品类 × 外卖占比 | `08_category_channel_mix` 的 takeaway_share |
| 留存率矩阵 | `09_member_cohort_retention` 的 retention_rate |
| 周报 / 月报 / 季报的门店日销售额和环比 | `14_period_report` 的 sales、change_vs_prev |

模拟数据的几个参考值：2026-05 收入 1,294,322、毛利率 25.0%、经营利润 −86,388（注入的“大促”异常）。
对不上时，先检查：日期表是否已标记、关系方向是否正确（只有桥表到日期是双向）、期间切片器选的是哪一期。

## 第 6 步：发布与作品集

- 文件 → 另存为 `HuajuIQ.pbix`（`.pbix` 里含数据，只用模拟/示例数据的版本才能公开）。
- 导出 PDF 或每页截图，放进项目 README 和简历作品集。
- 有 Power BI 服务账号的话：发布到工作区，可以生成网页链接（注意：只发布模拟/示例数据）。

## 和 PL-300 的对应

| PL-300 技能域 | 在本项目里做了什么 |
|---|---|
| Prepare the data | 参数化数据源、Power Query 设置类型、PostgreSQL 连接 |
| Model the data | 星型模型、关系与基数、日期表、隐藏键列、按列排序、计算列 vs 度量值 |
| Visualize and analyze | 切片器、条件格式、组合图、矩阵热力图、主题 |
| Deploy and maintain | 发布到工作区、只公开模拟/示例数据（数据安全） |
