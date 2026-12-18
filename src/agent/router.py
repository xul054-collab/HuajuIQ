"""规则模式：不用任何 API，用关键词判断要调用哪些工具，再把结果拼成回答。

流程：问题 → 识别月份 / 门店 / 指标 → 匹配意图（可同时命中两个）→ 调用工具 → 拼回答。
这和 GPT 模式用的是同一套工具，区别只是“谁来决定调用哪个工具、怎么组织语言”。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from src.agent.tools import ToolResult, Toolbox, parse_month, parse_period, parse_store

# (意图 → 工具, 关键词)。顺序就是优先级。
INTENTS: list[tuple[str, tuple[str, ...]]] = [
    ("reconciliation_status", ("对账", "差异", "核对", "对不上", "扣点", "退款")),
    ("explain_profit_change", ("为什么", "原因", "怎么回事", "下降", "下滑", "减少", "变差", "亏")),
    ("list_alerts", ("预警", "异常", "问题", "风险", "关注", "不对劲", "警报")),
    ("sales_forecast", ("预测", "下周", "未来", "备货", "接下来", "会卖")),
    ("store_ranking", ("排名", "排行", "最好", "最差", "最高", "最低", "哪家", "哪个店", "对比")),
    ("product_abc", ("商品", "产品", "品类", "ABC", "abc", "畅销", "主力", "长尾", "sku", "SKU")),
    ("data_coverage", ("哪些数据", "什么数据", "数据范围", "能分析", "能做什么", "功能", "覆盖")),
    ("kpi_overview", ("概况", "总结", "怎么样", "表现", "整体", "收入", "利润", "毛利", "经营")),
]

EXAMPLES = [
    "最近经营情况怎么样？",
    "哪家门店利润最高？",
    "最近有哪些需要关注的问题？",
    "利润为什么下降？",
    "预测下周的销售额",
    "哪些是主力商品？",
]


@dataclass
class Answer:
    text: str
    results: list[ToolResult] = field(default_factory=list)
    mode: str = "规则模式"


def _metric(q: str) -> str:
    if "利润率" in q:
        return "operating_margin"
    if "毛利" in q:
        return "gross_margin"
    if "利润" in q or "盈利" in q or "赚" in q:
        return "operating_profit"
    return "revenue"


def normalize_store(q: str, stores: list[str]) -> str | None:
    """支持几种常见说法：门店A / A店 / A门店；直营店3 / 直营3 / 3号店。"""
    s = parse_store(q, stores)
    if s:
        return s
    for st in stores:
        tail = re.sub(r"^(门店|直营店|加盟店)", "", st)
        if tail and (re.search(rf"(?<![A-Za-z0-9]){re.escape(tail)}\s*(号)?\s*(店|门店)", q)
                     or (st.startswith("直营店") and re.search(rf"直营\s*{re.escape(tail)}(?!\d)", q))):
            return st
    return None


def route(q: str, tb: Toolbox) -> list[tuple[str, dict]]:
    """返回要调用的工具和参数（最多两个）。"""
    month = parse_month(q, tb.months())
    store = normalize_store(q, tb.stores())
    period = parse_period(q, tb.months())
    if period and not any(k in q for k in ("为什么", "原因", "预警", "异常", "预测", "对账", "商品")):
        return [("period_summary", {"start_month": period[0], "end_month": period[1]})]
    hits = [name for name, kws in INTENTS if any(k in q for k in kws)]
    # “为什么”类问题里的“利润 / 收入”只是在描述现象，不再额外调用概况
    if "explain_profit_change" in hits and "kpi_overview" in hits:
        hits.remove("kpi_overview")
    # “哪家店利润最高”：排名优先，不当成概况
    if "store_ranking" in hits and "kpi_overview" in hits:
        hits.remove("kpi_overview")
    # 只问“异常 / 问题”，同时又提到“下降”，属于看预警
    if "list_alerts" in hits and "explain_profit_change" in hits and not any(k in q for k in ("为什么", "原因", "怎么回事")):
        hits.remove("explain_profit_change")
    if not hits:
        hits = ["kpi_overview"]
    calls = []
    for name in hits[:2]:
        args = {}
        if name in ("kpi_overview", "store_ranking", "explain_profit_change", "list_alerts") and month:
            args["month"] = month
        if name in ("explain_profit_change", "list_alerts", "sales_forecast") and store:
            args["store"] = store
        if (name == "explain_profit_change" and not month and tb.has_pnl
                and any(k in q for k in ("下降", "下滑", "减少", "变差", "亏"))):
            args["month"] = tb.latest_decline_month(store)       # 没说月份：找最近一次利润下降的月份
        if name == "store_ranking":
            args["metric"] = _metric(q)
        if name == "list_alerts" and "高" in q and ("严重" in q or "高级" in q or "高风险" in q):
            args["severity"] = "高"
        calls.append((name, args))
    return calls


def answer(q: str, tb: Toolbox) -> Answer:
    q = q.strip()
    if not q:
        return Answer("请输入一个问题，例如：" + "、".join(EXAMPLES[:3]))
    if re.fullmatch(r"(你好|您好|hi|hello|嗨|在吗|谢谢|感谢)[！!。.～~ ]*", q, flags=re.I):
        return Answer("你好！我可以回答关于经营数据的问题，例如：\n" + "\n".join(f"- {e}" for e in EXAMPLES))
    results, notes = [], []
    asked = re.search(r"(20\d{2}\s*[-年/.]\s*\d{1,2}|(?<!\d)\d{1,2}\s*月)", q)
    if asked and parse_period(q, tb.months()) is None and parse_month(q, tb.months()) not in tb.months():
        notes.append(f"数据里没有“{asked.group(0)}”，下面用现有数据回答（数据月份 {tb.months()[0]} ~ {tb.months()[-1]}）。")
    calls = route(q, tb)
    for name, args in calls:
        if name == "explain_profit_change" and "month" in args and args["month"] is None:
            args.pop("month")
            notes.append("最近几个月经营利润没有出现环比下降，下面是最近一个月的变化。")
        try:
            results.append(tb.run(name, args))
        except Exception as e:                     # 工具出错不让整个助手崩溃
            results.append(ToolResult(name, name, [f"这个工具暂时无法使用：{type(e).__name__}"]))
    lines = [f"_{n}_" for n in notes] + ([""] if notes else [])
    for r in results:
        lines.append(f"**{r.title}**")
        lines += [f"- {f}" for f in r.facts]
        lines.append("")
    lines.append("_以上数字都来自系统里的工具查询，可展开下方“查看依据”核对。_")
    return Answer("\n".join(lines).strip(), results)
