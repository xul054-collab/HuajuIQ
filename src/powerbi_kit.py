"""生成 Power BI 工具包（powerbi/ 文件夹）：Power Query 导入代码、DAX 度量值、主题配色。

Power Query 代码由 warehouse.TABLES 自动生成：仓库加了列，重新运行这个脚本，导入代码也会跟着更新。

用法：python -m src.powerbi_kit
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import config
from src.warehouse import TABLES

KIT_DIR = config.ROOT / "powerbi"

# 仓库的逻辑类型 → Power Query 类型。
# 金额用小数（type number）而不用定点小数（Currency.Type）：定点小数只保留 4 位，脱敏后的指数值会被四舍五入。
# 是/否（0/1）先按整数导入，Power BI 里 0/1 可以直接筛选。
M_TYPES = {"text": "type text", "date": "type date", "int": "Int64.Type", "bool": "Int64.Type",
           "money": "type number", "num": "type number"}

# Power BI 模型关系：(多的一端 表[列], 一的一端 表[列])。除了桥表到日期，都是单向筛选（维度 → 事实）
RELATIONSHIPS = [
    ("bridge_period_date[period_key]", "dim_period[period_key]"),
    ("bridge_period_date[date_key]", "dim_date[date_key]"),
    ("fact_sales[date_key]", "dim_date[date_key]"),
    ("fact_sales[store_key]", "dim_store[store_key]"),
    ("fact_sales[product_key]", "dim_product[product_key]"),
    ("fact_store_day[date_key]", "dim_date[date_key]"),
    ("fact_store_day[store_key]", "dim_store[store_key]"),
    ("fact_store_month[month_date]", "dim_date[date_key]"),
    ("fact_store_month[store_key]", "dim_store[store_key]"),
    ("fact_member_month[month_date]", "dim_date[date_key]"),
    ("fact_member_month[store_key]", "dim_store[store_key]"),
    ("fact_forecast[date_key]", "dim_date[date_key]"),
    ("fact_forecast[store_key]", "dim_store[store_key]"),
    ("fact_alert[store_key]", "dim_store[store_key]"),
]


def power_query() -> str:
    """每张表一段 Power Query（M 语言）代码。在 Power BI 里先建一个参数 DataFolder（CSV 所在文件夹）。"""
    parts = ["// HuajuIQ 数据仓库导入代码（由 src/powerbi_kit.py 自动生成，请勿手改）",
             "// 用法：先新建参数 DataFolder = CSV 文件夹的完整路径（末尾不要带 \\），",
             "//       再为下面每张表新建一个“空查询”，把对应的 let … in 代码粘贴进“高级编辑器”，查询名称改成表名。", ""]
    for name, spec in TABLES.items():
        types = ",\n        ".join(f'{{"{c}", {M_TYPES[t]}}}' for c, t in spec["cols"].items())
        parts.append(f"""// ===== {name}：{spec['comment']} =====
let
    Source = Csv.Document(File.Contents(DataFolder & "\\{name}.csv"),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),
    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    // 去掉文件开头的 BOM 标记（有的版本会把它带进第一列的列名）
    Headers = Table.TransformColumnNames(Promoted, each Text.Replace(_, Character.FromNumber(65279), "")),
    Typed = Table.TransformColumnTypes(Headers, {{
        {types}
    }}, "en-US")
in
    Typed
""")
    return "\n".join(parts)


MEASURES = r"""// HuajuIQ DAX 度量值
// 用法：在 Power BI 里新建一张空表 _度量值（主页 → 输入数据 → 直接确定），
//       然后在这张表上“新建度量值”，把下面每一段（度量值名称 = 公式）逐个粘贴进去。
// 说明：所有比率都用 DIVIDE，分母为 0 时返回空值而不是报错。

// ---------------- 销售（收银流水口径，日粒度）----------------
销售额 = SUM ( fact_sales[net_amount] )

原价金额 = SUM ( fact_sales[gross_amount] )

折扣率 = DIVIDE ( SUM ( fact_sales[discount_amount] ), [原价金额] )

销量 = SUM ( fact_sales[quantity] )

门店日销售额 = SUM ( fact_store_day[net_amount] )

小票数 = SUM ( fact_store_day[tickets] )

// 客单价不能从商品粒度加总：用门店日汇总的销售额 ÷ 小票数
客单价 = DIVIDE ( [门店日销售额], [小票数] )

外卖占比 = DIVIDE ( SUM ( fact_store_day[takeaway_amount] ), [门店日销售额] )

// 7 日移动平均：以当前日期为终点往前 7 天
销售额 7日移动平均 =
AVERAGEX (
    DATESINPERIOD ( dim_date[date_key], MAX ( dim_date[date_key] ), -7, DAY ),
    [门店日销售额]
)

销售额 年初至今 = TOTALYTD ( [销售额], dim_date[date_key] )

// 上期 / 环比：配合下面的“报告期间”切片器使用
门店日销售额 上期 = 
VAR t = SELECTEDVALUE ( dim_period[period_type] )
VAR n = SELECTEDVALUE ( dim_period[period_seq] )
RETURN
    IF (
        NOT ISBLANK ( n ),
        // 选了某一期：同类型的前一期
        CALCULATE ( [门店日销售额], REMOVEFILTERS ( dim_period ), dim_period[period_type] = t, dim_period[period_seq] = n - 1 ),
        // 没选期间（例如按月份做行的表格）：上个月
        CALCULATE ( [门店日销售额], DATEADD ( dim_date[date_key], -1, MONTH ) )
    )

门店日销售额 环比 = DIVIDE ( [门店日销售额] - [门店日销售额 上期], [门店日销售额 上期] )

// ---------------- 报告期间（周报 / 月报 / 季报）----------------
// 页面上放两个切片器：dim_period[period_type]（周报 / 月报 / 季报，单选）和 dim_period[period_key]（哪一期，单选）。
// 选中一期 → 通过桥表 bridge_period_date 筛选出这一期的日期 → 所有度量值自动只算这一期。
// “上期” = 同一类型的前一期（周报的上一周、月报的上个月、季报的上个季度）。
_报告类型 = SELECTEDVALUE ( dim_period[period_type] )

// 卡片上显示当前看的是哪一期；切换了报告类型但还没重新选期间时给出提示
当前期间 =
SWITCH (
    TRUE (),
    HASONEVALUE ( dim_period[period_key] ), SELECTEDVALUE ( dim_period[period_key] ),
    ISEMPTY ( VALUES ( dim_period[period_key] ) ), "请重新选择期间",
    "全部期间"
)

// 周报没有损益：经营报表是按月出的，拆不到周
损益提示 =
IF ( [_报告类型] = "周报", "周报只看收银销售额；收入、毛利、费用来自月度经营报表，请切换到月报或季报查看。" )

// ---------------- 损益（经营报表口径，月粒度；周报下显示为空）----------------
收入 = IF ( [_报告类型] = "周报", BLANK (), SUM ( fact_store_month[revenue] ) )

毛利 = IF ( [_报告类型] = "周报", BLANK (), SUM ( fact_store_month[gross_profit] ) )

毛利率 = DIVIDE ( [毛利], [收入] )

经营费用 = IF ( [_报告类型] = "周报", BLANK (), SUM ( fact_store_month[opex] ) )

经营利润 = IF ( [_报告类型] = "周报", BLANK (), SUM ( fact_store_month[operating_profit] ) )

经营利润率 = DIVIDE ( [经营利润], [收入] )

人工占比 = DIVIDE ( SUM ( fact_store_month[labor] ), [收入] )

房租占比 = DIVIDE ( SUM ( fact_store_month[rent] ), [收入] )

收入 上期 = 
VAR t = SELECTEDVALUE ( dim_period[period_type] )
VAR n = SELECTEDVALUE ( dim_period[period_seq] )
RETURN
    IF (
        NOT ISBLANK ( n ),
        // 选了某一期：同类型的前一期
        CALCULATE ( [收入], REMOVEFILTERS ( dim_period ), dim_period[period_type] = t, dim_period[period_seq] = n - 1 ),
        // 没选期间（例如按月份做行的表格）：上个月
        CALCULATE ( [收入], DATEADD ( dim_date[date_key], -1, MONTH ) )
    )

收入 环比 = DIVIDE ( [收入] - [收入 上期], [收入 上期] )

毛利率 上期 = 
VAR t = SELECTEDVALUE ( dim_period[period_type] )
VAR n = SELECTEDVALUE ( dim_period[period_seq] )
RETURN
    IF (
        NOT ISBLANK ( n ),
        // 选了某一期：同类型的前一期
        CALCULATE ( [毛利率], REMOVEFILTERS ( dim_period ), dim_period[period_type] = t, dim_period[period_seq] = n - 1 ),
        // 没选期间（例如按月份做行的表格）：上个月
        CALCULATE ( [毛利率], DATEADD ( dim_date[date_key], -1, MONTH ) )
    )

// 单位是“百分点”：0.05 表示上升 5 个百分点
毛利率 变化 = [毛利率] - [毛利率 上期]

经营利润 上期 = 
VAR t = SELECTEDVALUE ( dim_period[period_type] )
VAR n = SELECTEDVALUE ( dim_period[period_seq] )
RETURN
    IF (
        NOT ISBLANK ( n ),
        // 选了某一期：同类型的前一期
        CALCULATE ( [经营利润], REMOVEFILTERS ( dim_period ), dim_period[period_type] = t, dim_period[period_seq] = n - 1 ),
        // 没选期间（例如按月份做行的表格）：上个月
        CALCULATE ( [经营利润], DATEADD ( dim_date[date_key], -1, MONTH ) )
    )

经营费用 上期 = 
VAR t = SELECTEDVALUE ( dim_period[period_type] )
VAR n = SELECTEDVALUE ( dim_period[period_seq] )
RETURN
    IF (
        NOT ISBLANK ( n ),
        // 选了某一期：同类型的前一期
        CALCULATE ( [经营费用], REMOVEFILTERS ( dim_period ), dim_period[period_type] = t, dim_period[period_seq] = n - 1 ),
        // 没选期间（例如按月份做行的表格）：上个月
        CALCULATE ( [经营费用], DATEADD ( dim_date[date_key], -1, MONTH ) )
    )

// 收入增长、利润却下降时显示提示（放在表格或卡片里）
收入增长利润下降 =
IF ( [收入] > [收入 上期] && [经营利润] < [经营利润 上期], "⚠ 收入增长但利润下降" )

// 利润桥：利润变化 = 收入影响 + 毛利率影响 + 费用影响（三项相加等于利润变化）
利润变化 = [经营利润] - [经营利润 上期]

利润桥 收入影响 = ( [收入] - [收入 上期] ) * [毛利率 上期]

利润桥 毛利率影响 = [收入] * ( [毛利率] - [毛利率 上期] )

利润桥 费用影响 = - ( [经营费用] - [经营费用 上期] )

门店利润排名 =
IF (
    // 空白门店（事实表里没有匹配的维度行）不参与排名
    HASONEVALUE ( dim_store[store_name] ) && NOT ISBLANK ( [经营利润] ),
    RANKX (
        FILTER ( ALLSELECTED ( dim_store[store_name] ), NOT ISBLANK ( [经营利润] ) ),
        [经营利润], , DESC, DENSE
    )
)

// ---------------- 商品 ABC（帕累托）----------------
商品销售额占比 = DIVIDE ( [销售额], CALCULATE ( [销售额], ALLSELECTED ( dim_product ) ) )

// 销售额不低于当前商品的所有商品的销售额合计 ÷ 全部销售额
商品累计占比 =
VAR cur = [销售额]
VAR total = CALCULATE ( [销售额], ALLSELECTED ( dim_product ) )
VAR cum =
    SUMX (
        FILTER ( ALLSELECTED ( dim_product[product_name] ), CALCULATE ( [销售额] ) >= cur ),
        CALCULATE ( [销售额] )
    )
RETURN
    IF ( NOT ISBLANK ( cur ), DIVIDE ( cum, total ) )

// 进入该商品之前的累计占比 < 70% 为 A，< 90% 为 B，其余为 C（和 SQL、Python 版规则一致）
ABC分类 =
// 变量不能叫 before：它是 DAX 的保留字
VAR cum_before = [商品累计占比] - [商品销售额占比]
RETURN
    IF (
        NOT ISBLANK ( [销售额] ),
        SWITCH ( TRUE (), cum_before < 0.7, "A", cum_before < 0.9, "B", "C" )
    )

// ---------------- 会员（需要会员消费数据）----------------
会员数 = DISTINCTCOUNT ( fact_member_month[member_key] )

会员消费额 = SUM ( fact_member_month[net_amount] )

人均会员消费 = DIVIDE ( [会员消费额], [会员数] )

// 留存率：配合下面两个“计算列”使用，矩阵的行 = 首次消费月，列 = 第几个月
留存率 = DIVIDE ( [会员数], CALCULATE ( [会员数], fact_member_month[第几个月] = 0 ) )

// ---------------- 预测与预警 ----------------
预测销售额 = SUM ( fact_forecast[forecast_amount] )

最近7天实际 =
VAR lastDay = CALCULATE ( MAX ( fact_store_day[date_key] ), REMOVEFILTERS ( dim_date ) )
RETURN
    CALCULATE ( [门店日销售额], DATESBETWEEN ( dim_date[date_key], lastDay - 6, lastDay ) )

预测 vs 最近7天 = DIVIDE ( [预测销售额] - [最近7天实际], [最近7天实际] )

预警数 = COUNTROWS ( fact_alert )

高级预警数 = CALCULATE ( [预警数], fact_alert[severity] = "High" )

// 预警等级颜色：表格 → 单元格元素 → 背景色 → 格式样式“字段值” → 选这个度量值（字体设成白色）
预警颜色 =
SWITCH (
    SELECTEDVALUE ( fact_alert[severity] ),
    "High", "#B71C1C",
    "Mid", "#EF6C00",
    "Low", "#2E7D32"
)


// ================= 计算列（不是度量值）=================
// 在 fact_member_month 表上“新建列”，分别粘贴：
//
// 首次消费月 =
// CALCULATE ( MIN ( fact_member_month[month_date] ), ALLEXCEPT ( fact_member_month, fact_member_month[member_key] ) )
//
// 第几个月 = DATEDIFF ( fact_member_month[首次消费月], fact_member_month[month_date], MONTH )
"""


# 和网站看板（src/dashboard_ui.py 的 SERIES）同一套配色；这里单独写一份，生成工具包时不需要加载看板组件
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]


def theme() -> dict:
    return {
        "name": "HuajuIQ",
        "dataColors": SERIES,
        "good": "#008a17", "neutral": "#f2a600", "bad": "#ec4647",
        "maximum": "#257de0", "center": "#f2f2f2", "minimum": "#ffffff",
        "background": "#ffffff", "foreground": "#252423", "tableAccent": "#257de0",
        "textClasses": {
            "callout": {"fontSize": 28, "fontFace": "Microsoft YaHei UI", "color": "#252423"},
            "title": {"fontSize": 13, "fontFace": "Microsoft YaHei UI", "color": "#252423"},
            "header": {"fontSize": 12, "fontFace": "Microsoft YaHei UI", "color": "#252423"},
            "label": {"fontSize": 10, "fontFace": "Microsoft YaHei UI", "color": "#666666"},
        },
    }


# 双向筛选的关系：选中一期（dim_period）→ 桥表 → 日期维度，日期维度再筛选所有事实表
BOTH_DIRECTIONS = {("bridge_period_date[date_key]", "dim_date[date_key]")}


def relationships_md() -> str:
    lines = ["| 多的一端 | 一的一端 | 基数 | 筛选方向 |", "|---|---|---|---|"]
    lines += [f"| `{a}` | `{b}` | 多对一 | "
              + ("**双向**（期间 → 桥表 → 日期）" if (a, b) in BOTH_DIRECTIONS else "单向（维度 → 事实）") + " |"
              for a, b in RELATIONSHIPS]
    lines += ["", "另外：`dim_period[period_key]` 按 `period_seq` 排序，`fact_alert[severity]` 按 `severity_rank` 排序"
              "（表格视图 → 选中列 → 列工具 → 按列排序）；`dim_date` 标记为日期表（日期列 `date_key`）。"]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# TMDL 脚本：一次性写入全部度量值，带数字格式和显示文件夹
# ---------------------------------------------------------------------------
FOLDERS = {"报告期间": "0 报告期间", "销售": "1 销售", "损益": "2 损益", "商品": "3 商品", "会员": "4 会员",
           "预测与预警": "5 预测与预警"}
TEXT_MEASURES = {"_报告类型", "当前期间", "损益提示", "收入增长利润下降", "ABC分类", "预警颜色"}
TWO_DECIMALS = {"销量", "客单价", "人均会员消费"}
HIDDEN = {"_报告类型"}


def parse_measures(text: str = None) -> list[dict]:
    """把 MEASURES 拆成 [{name, expr, folder}]。度量值之间用空行分隔；整行注释不进公式。"""
    text = MEASURES if text is None else text
    text = text.split("// ================= 计算列")[0]
    out, folder = [], ""
    for chunk in re.split(r"\n\s*\n", text):
        lines = chunk.strip("\n").splitlines()
        for ln in lines:
            m = re.match(r"// -+ (\S+?)[（ -]", ln)
            if m:
                folder = next((v for k, v in FOLDERS.items() if m.group(1).startswith(k)), folder)
        body = [ln for ln in lines if not ln.lstrip().startswith("//")]
        if not body:
            continue
        m = re.match(r"^(\S[^=]*?) =\s*(.*)$", body[0])
        if not m:
            continue
        expr = "\n".join(([m.group(2)] if m.group(2) else []) + body[1:]).strip()
        out.append(dict(name=m.group(1).strip(), expr=expr, folder=folder))
    return out


def measure_format(name: str) -> str | None:
    if name in TEXT_MEASURES:
        return None
    if name in TWO_DECIMALS:
        return "#,0.00"
    if not name.startswith(("利润变化", "利润桥")) and any(k in name for k in ("率", "占比", "环比", "vs", "变化")):
        return "0.0%"
    return "#,0"


def tmdl(table: str = "_度量值") -> str:
    """TMDL 视图脚本：粘贴到 Power BI 的 TMDL 视图 → 应用。已有的同名度量值会被覆盖，其他度量值不受影响。"""
    out = ["createOrReplace", "", f"\tref table '{table}'", ""]
    for m in parse_measures():
        out.append(f"\t\tmeasure '{m['name']}' = ```")
        out += [f"\t\t\t\t{ln}" for ln in m["expr"].splitlines()]
        out.append("\t\t\t\t```")
        fmt = measure_format(m["name"])
        if fmt:
            out.append(f'\t\t\tformatString: "{fmt}"')
        if m["name"] in HIDDEN:
            out.append("\t\t\tisHidden")
        out.append(f"\t\t\tdisplayFolder: {m['folder']}")
        out.append("")
    return "\n".join(out)


def write(folder: Path = KIT_DIR) -> Path:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "power_query.m").write_text(power_query(), encoding="utf-8")
    (folder / "measures.dax").write_text(MEASURES.strip() + "\n", encoding="utf-8")
    (folder / "huajuiq_theme.json").write_text(json.dumps(theme(), ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "measures.tmdl").write_text(tmdl(), encoding="utf-8")
    (folder / "relationships.md").write_text("# Power BI 模型关系\n\n" + relationships_md() + "\n", encoding="utf-8")
    return folder


if __name__ == "__main__":
    print(f"[powerbi] 工具包 → {write()}")
