"""AI 助手的工具层。

设计原则：
1. 每个工具只做一件事，参数简单（月份、门店、指标），返回 ToolResult：
   - facts：几句可以直接念给用户听的结论（数字已按“是否隐藏金额”格式化）；
   - table：支撑结论的数据表；
   - source：数据来自哪张表 / 哪个模型，方便核对。
2. 助手（规则模式或 GPT）只能通过这些工具拿数据。GPT 看到的也只是工具返回的汇总结果，不是原始明细。
3. 隐藏金额时，所有金额都变成指数（首月直营收银总额 = 100），比率（毛利率等）照常显示。
4. TOOL_SPECS 用 JSON Schema 描述每个工具，规则模式和 GPT 共用同一套工具。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from src import dashboard_data as D

MONEY = ["sales", "revenue", "cogs", "gross_profit", "opex", "labor", "rent", "utilities", "marketing",
         "waste_cost", "operating_profit"]
METRICS = {"revenue": "收入", "gross_margin": "毛利率", "operating_profit": "经营利润",
           "operating_margin": "经营利润率", "sales": "收银销售额"}
CN = {"store": "门店", "month": "月份", "sales": "收银销售额", "revenue": "收入", "cogs": "销售成本",
      "gross_profit": "毛利", "gross_margin": "毛利率", "opex": "费用合计", "labor": "人工", "rent": "房租",
      "utilities": "水电", "marketing": "营销", "waste_cost": "损耗", "operating_profit": "经营利润",
      "operating_margin": "经营利润率"}


@dataclass
class ToolResult:
    name: str
    title: str
    facts: list[str]
    table: pd.DataFrame | None = None
    source: str = ""
    args: dict = field(default_factory=dict)
    masked: bool = False                      # 结果里的金额是否已指数化（页面按这个格式化）

    def as_text(self, max_rows: int = 12) -> str:
        """给 GPT 看的紧凑文本：结论 + 前几行表格（已脱敏）。"""
        out = [f"[{self.title}]"] + [f"- {f}" for f in self.facts]
        if self.table is not None and len(self.table):
            out.append(self.table.head(max_rows).to_csv(index=False))
        out.append(f"数据来源：{self.source}")
        return "\n".join(out)


class Fmt:
    def __init__(self, masker: D.Masker):
        self.mk = masker

    def money(self, v) -> str:
        if v is None or pd.isna(v):
            return "—"
        return f"指数 {v:,.1f}" if self.mk.enabled else f"¥{v:,.0f}"

    @staticmethod
    def pct(v) -> str:
        return "—" if v is None or pd.isna(v) else f"{v:.1%}"

    @staticmethod
    def pp(v) -> str:
        return "—" if v is None or pd.isna(v) else f"{v * 100:+.1f} 个百分点"

    @staticmethod
    def chg(cur, prev) -> str:
        if prev is None or pd.isna(prev) or prev == 0 or pd.isna(cur):
            return "—"
        return f"{(cur - prev) / abs(prev):+.1%}"


def _cn(df: pd.DataFrame) -> pd.DataFrame:
    return df.rename(columns=CN)


class Toolbox:
    """mode = D.SIM / D.REAL；masker 决定是否隐藏金额；load(fn_name, *args) 用来调用 dashboard_data 里的函数
    （网页里会换成带缓存的版本，测试里直接调用）。"""

    def __init__(self, mode: str, masker: D.Masker | None = None,
                 load: Callable | None = None):
        self.mode = mode
        self.mk = masker or D.Masker(False)
        self.f = Fmt(self.mk)
        self.load = load or (lambda name, *a: getattr(D, name)(*a))
        self._sm = None

    # ------------------------------------------------------------------ 基础数据
    def store_month(self) -> pd.DataFrame:
        """门店 × 月份的统一宽表（模拟、真实两种数据列名一致；金额已按需指数化）。"""
        if self._sm is None:
            if self.mode == D.SIM:
                df = self.load("sim_store_monthly").rename(columns={"store_name_alias": "store", "net_revenue": "revenue"})
                df["sales"] = df["revenue"]
            else:
                pnl = self.load("real_direct_pnl")
                pos = self.load("real_store_history")[["store", "month", "sales"]]
                df = pos.merge(pnl, on=["store", "month"], how="outer")
                df = df[df["store"].isin(set(pnl["store"]) | set(pos["store"]))]
            keep = ["store", "month"] + [c for c in MONEY + ["gross_margin", "operating_margin"] if c in df]
            self._sm = self.mk.apply(df[keep].sort_values(["store", "month"]).reset_index(drop=True), MONEY)
        return self._sm

    @property
    def has_pnl(self) -> bool:
        sm = self.store_month()
        return "revenue" in sm and sm["revenue"].notna().any()

    NEED_PNL = "需要上传“直营门店经营报表”才能分析收入、毛利和利润；目前只能按收银流水分析销售。"

    def sales_overview(self, month: str | None = None) -> ToolResult:
        """没有经营报表时的概况：按收银流水。"""
        sm = self.store_month()
        sm = sm[sm["sales"].notna()]
        g = sm.groupby("month", as_index=False)["sales"].sum().sort_values("month")
        m = month if month in set(g["month"]) else g["month"].iloc[-1]
        cur = g[g["month"] == m].iloc[0]
        prev = g[g["month"] < m]
        f = self.f
        facts = [f"{m} 收银销售额 {f.money(cur['sales'])}（环比 "
                 f"{f.chg(cur['sales'], prev['sales'].iloc[-1]) if len(prev) else '—'}），共 {sm['store'].nunique()} 家门店。"]
        t = sm[sm["month"] == m].sort_values("sales", ascending=False)
        if len(t) > 1:
            facts.append(f"销售额最高 {t.iloc[0]['store']}（{f.money(t.iloc[0]['sales'])}），"
                         f"最低 {t.iloc[-1]['store']}（{f.money(t.iloc[-1]['sales'])}）。")
        facts.append(self.NEED_PNL)
        return ToolResult("kpi_overview", "销售概况（收银流水）", facts, _cn(g), self._source("收银销售流水"),
                          {"month": m})

    def months(self) -> list[str]:
        return sorted(self.store_month()["month"].dropna().unique())

    def stores(self) -> list[str]:
        return sorted(self.store_month()["store"].dropna().unique())

    def _source(self, what: str) -> str:
        base = "模拟数据库（data/huajuiq.db）" if self.mode == D.SIM else "真实数据库（脱敏，仅本地）"
        return f"{base} · {what}"

    def _pick_month(self, month: str | None, need: str = "operating_profit") -> str | None:
        sm = self.store_month()
        have = sorted(sm.loc[sm[need].notna(), "month"].unique()) if need in sm else self.months()
        if not have:
            return None
        if month and month in have:
            return month
        if month:                                   # 只给了月份数字，例如 "09"
            hit = [m for m in have if m.endswith("-" + month[-2:])]
            if hit:
                return hit[-1]
        return have[-1]

    def latest_decline_month(self, store: str | None = None) -> str | None:
        """经营利润比上月下降的最近一个月（回答“利润为什么下降”但没说月份时用）。"""
        sm = self.store_month()
        d = sm[sm["store"] == store] if store else self.company_month()
        d = d[d["operating_profit"].notna()].sort_values("month")
        down = d[d["operating_profit"].diff() < 0]
        return down["month"].iloc[-1] if len(down) else None

    def company_month(self) -> pd.DataFrame:
        sm = self.store_month()
        cols = [c for c in MONEY if c in sm]
        # 只汇总有损益数据的门店（收入 > 0）；没有损益表的月份收入为空
        g = sm.groupby("month")[cols].sum(min_count=1).reset_index()
        g["gross_margin"] = g["gross_profit"] / g["revenue"]
        g["operating_margin"] = g["operating_profit"] / g["revenue"]
        return g

    # ------------------------------------------------------------------ 工具 1：经营概况
    def kpi_overview(self, month: str | None = None) -> ToolResult:
        if not self.has_pnl:
            return self.sales_overview(month)
        cm = self.company_month()
        m = self._pick_month(month, "revenue")
        cur = cm[cm["month"] == m].iloc[0]
        prev_rows = cm[cm["month"] < m]
        prev = prev_rows.iloc[-1] if len(prev_rows) else None
        f = self.f
        facts = [f"{m} 收入 {f.money(cur['revenue'])}（环比 {f.chg(cur['revenue'], None if prev is None else prev['revenue'])}），"
                 f"毛利率 {f.pct(cur['gross_margin'])}，经营利润 {f.money(cur['operating_profit'])}，"
                 f"经营利润率 {f.pct(cur['operating_margin'])}。"]
        if prev is not None:
            facts.append(f"和上月（{prev['month']}）相比：毛利率 {f.pp(cur['gross_margin'] - prev['gross_margin'])}，"
                         f"经营利润率 {f.pp(cur['operating_margin'] - prev['operating_margin'])}。")
        ins = D.insight_revenue_up_profit_down(cm, revenue="revenue", show_amounts=not self.mk.enabled)
        facts += [i for i in ins if i.startswith(m)]
        loss = self.store_month()
        loss = loss[(loss["month"] == m) & (loss["operating_profit"] < 0)]["store"].tolist()
        if loss:
            facts.append(f"本月经营亏损的门店：{'、'.join(loss)}。")
        t = _cn(cm[["month", "revenue", "gross_margin", "operating_profit", "operating_margin"]])
        return ToolResult("kpi_overview", "经营概况", facts, t, self._source("门店月度损益汇总"), {"month": m})

    # ------------------------------------------------------------------ 工具 1b：区间汇总（季度、半年、全年）
    def period_summary(self, start_month: str | None = None, end_month: str | None = None) -> ToolResult:
        if not self.has_pnl:
            sm = self.store_month()
            p = sm[sm["sales"].notna() & (sm["month"] >= (start_month or "")) & (sm["month"] <= (end_month or "9999"))]
            if not len(p):
                return ToolResult("period_summary", "区间汇总", [f"{start_month} ~ {end_month} 没有数据。"])
            g = p.groupby("month", as_index=False)["sales"].sum()
            facts = [f"{g['month'].iloc[0]} ~ {g['month'].iloc[-1]} 收银销售额合计 {self.f.money(g['sales'].sum())}，"
                     f"最高的月份 {g.loc[g['sales'].idxmax(), 'month']}。", self.NEED_PNL]
            return ToolResult("period_summary", "区间汇总（收银流水）", facts, _cn(g), self._source("收银销售流水"),
                              {"start_month": start_month, "end_month": end_month})
        cm = self.company_month()
        cm = cm[cm["revenue"].notna()].sort_values("month")
        have = cm["month"].tolist()
        p = cm[(cm["month"] >= (start_month or "")) & (cm["month"] <= (end_month or "9999"))]
        f = self.f
        if not len(p):
            return ToolResult("period_summary", "区间汇总",
                              [f"{start_month or ''} ~ {end_month or ''} 没有数据；现有数据月份 {have[0]} ~ {have[-1]}。"],
                              None, self._source("门店月度损益汇总"))
        start, end = p["month"].iloc[0], p["month"].iloc[-1]
        rev, gp, op = p["revenue"].sum(), p["gross_profit"].sum(), p["operating_profit"].sum()
        facts = [f"{start} ~ {end}（{len(p)} 个月）合计：收入 {f.money(rev)}，毛利率 {f.pct(gp / rev)}，"
                 f"经营利润 {f.money(op)}，经营利润率 {f.pct(op / rev)}。"]
        if (start_month and start_month < have[0]) or (end_month and end_month > have[-1]):
            facts.append(f"注意：数据只覆盖 {have[0]} ~ {have[-1]}，上面按实际有数据的月份计算。")
        best, worst = p.loc[p["operating_profit"].idxmax()], p.loc[p["operating_profit"].idxmin()]
        facts.append(f"经营利润最高的月份 {best['month']}（{f.money(best['operating_profit'])}），"
                     f"最低的月份 {worst['month']}（{f.money(worst['operating_profit'])}）。")
        loss = p[p["operating_profit"] < 0]["month"].tolist()
        if loss:
            facts.append(f"亏损月份：{'、'.join(loss)}。")
        facts.append(f"毛利率区间 {f.pct(p['gross_margin'].min())} ~ {f.pct(p['gross_margin'].max())}；"
                     f"首月到末月收入变化 {f.chg(p['revenue'].iloc[-1], p['revenue'].iloc[0])}。")
        # 同期门店表现
        sm = self.store_month()
        sp = sm[(sm["month"] >= start) & (sm["month"] <= end) & sm["revenue"].notna()]
        if len(sp):
            g = sp.groupby("store")[["revenue", "operating_profit"]].sum()
            g["operating_margin"] = g["operating_profit"] / g["revenue"]
            g = g.sort_values("operating_profit", ascending=False)
            facts.append(f"区间内经营利润最高的门店 {g.index[0]}（{f.money(g['operating_profit'].iloc[0])}），"
                         f"最低 {g.index[-1]}（{f.money(g['operating_profit'].iloc[-1])}）。")
        t = _cn(p[["month", "revenue", "gross_margin", "opex", "operating_profit", "operating_margin"]])
        return ToolResult("period_summary", f"区间汇总（{start} ~ {end}）", facts, t,
                          self._source("门店月度损益汇总"), {"start_month": start, "end_month": end})

    # ------------------------------------------------------------------ 工具 2：门店排名
    def store_ranking(self, month: str | None = None, metric: str = "revenue") -> ToolResult:
        metric = metric if metric in METRICS else "revenue"
        sm = self.store_month()
        note = None
        if metric != "sales" and (metric not in sm or sm[metric].isna().all()):
            note = (f"没有{METRICS[metric]}数据，" + self.NEED_PNL + "下面按收银销售额排名。")
            metric = "sales"
        m = self._pick_month(month, metric if metric in sm else "revenue")
        t = sm[(sm["month"] == m) & sm[metric].notna()].sort_values(metric, ascending=False)
        is_ratio = metric.endswith("margin")
        show = (lambda v: self.f.pct(v)) if is_ratio else self.f.money
        facts = []
        if len(t):
            best, worst = t.iloc[0], t.iloc[-1]
            facts.append(f"{m} 按{METRICS[metric]}排名：最高 {best['store']}（{show(best[metric])}），"
                         f"最低 {worst['store']}（{show(worst[metric])}），共 {len(t)} 家门店。")
            if metric in ("revenue", "sales") and t[metric].sum() > 0:
                top_share = best[metric] / t[metric].sum()
                facts.append(f"第一名占全部门店合计的 {top_share:.0%}。")
        if note:
            facts.append(note)
        cols = ["store", metric] + [c for c in ("revenue", "gross_margin", "operating_profit", "operating_margin")
                                     if c != metric and c in t and t[c].notna().any()]
        return ToolResult("store_ranking", f"门店排名（{METRICS[metric]}）", facts, _cn(t[cols]),
                          self._source("门店月度损益"), {"month": m, "metric": metric})

    # ------------------------------------------------------------------ 工具 3：利润变化原因
    def explain_profit_change(self, month: str | None = None, store: str | None = None) -> ToolResult:
        if not self.has_pnl:
            return ToolResult("explain_profit_change", "利润变化原因", [self.NEED_PNL], None, self._source("—"))
        sm = self.store_month()
        if store and store in set(sm["store"]):
            d = sm[sm["store"] == store].copy()
            who = store
        else:
            d = self.company_month()
            store, who = None, "全公司"
        d = d[d["operating_profit"].notna()].sort_values("month")
        m = self._pick_month(month, "operating_profit")
        if m not in set(d["month"]) or (d["month"] < m).sum() == 0:
            return ToolResult("explain_profit_change", "利润变化原因",
                              [f"{who} 在 {m} 没有可以比较的上月损益数据。"], None, self._source("门店月度损益"))
        cur = d[d["month"] == m].iloc[0]
        prev = d[d["month"] < m].iloc[-1]
        f = self.f
        d_profit = cur["operating_profit"] - prev["operating_profit"]
        # 拆解：经营利润变化 = 收入变化带来的毛利 + 毛利率变化带来的毛利 − 费用增加
        vol = (cur["revenue"] - prev["revenue"]) * prev["gross_margin"]
        mar = cur["revenue"] * (cur["gross_margin"] - prev["gross_margin"])
        opx = cur["opex"] - prev["opex"]
        parts = pd.DataFrame([
            ("收入变化（按上月毛利率）", vol),
            ("毛利率变化", mar),
            ("费用变化（增加记为负）", -opx),
        ], columns=["因素", "对经营利润的影响"])
        facts = [f"{who} {m} 经营利润 {f.money(cur['operating_profit'])}，上月 {f.money(prev['operating_profit'])}，"
                 f"{'增加' if d_profit >= 0 else '减少'} {f.money(abs(d_profit))}。"]
        main = parts.iloc[parts["对经营利润的影响"].abs().idxmax()]
        facts.append(f"拆开来看：收入变化带来 {f.money(vol)}，毛利率变化（{f.pct(prev['gross_margin'])} → "
                     f"{f.pct(cur['gross_margin'])}）带来 {f.money(mar)}，费用变化带来 {f.money(-opx)}。"
                     f"影响最大的是“{main['因素']}”。")
        # 费用明细里变化最大的项目
        items = [c for c in ("labor", "rent", "utilities", "marketing", "waste_cost") if c in d and pd.notna(cur.get(c))]
        if items:
            ch = pd.Series({CN[c]: cur[c] - prev[c] for c in items}).sort_values(key=abs, ascending=False)
            if abs(ch.iloc[0]) > 0:
                facts.append(f"费用里变化最大的是{ch.index[0]}（{'+' if ch.iloc[0] > 0 else '−'}{f.money(abs(ch.iloc[0]))}）。")
        # 模拟数据：哪些商品毛利率掉得最多（打折或进价上涨）
        if self.mode == D.SIM and mar < 0 and store is None:
            pm = self.load("sim_product_monthly")
            a = pm[pm["month"] == m].set_index("product_name")["gross_margin"]
            b = pm[pm["month"] == prev["month"]].set_index("product_name")["gross_margin"]
            drop = (a - b).dropna().sort_values().head(3)
            drop = drop[drop < -0.02]
            if len(drop):
                facts.append("毛利率下降最多的商品：" + "、".join(f"{k}（{v * 100:+.1f} 个百分点）" for k, v in drop.items())
                             + "。可能是促销打折或进价上涨，可在“异常预警”里查看成本预警。")
        # 同月的相关预警
        al = self.load("alerts", self.mode)
        rel = al[(al["start"].str[:7] == m) & al["type"].isin(["毛利率下降", "进货单价上涨", "费用占比异常",
                                                              "收入增长但利润下降", "损耗突增"])]
        if store:
            rel = rel[rel["store"] == store]
        if len(rel):
            facts.append(f"同月相关预警 {len(rel)} 条，例如：{rel.iloc[0]['evidence']}。")
        return ToolResult("explain_profit_change", "利润变化原因", facts,
                          parts.assign(对经营利润的影响=parts["对经营利润的影响"].round(1)),
                          self._source("门店月度损益（经营利润变化拆解）+ 异常预警"),
                          {"month": m, "store": store})

    # ------------------------------------------------------------------ 工具 4：异常预警
    def list_alerts(self, store: str | None = None, month: str | None = None,
                    severity: str | None = None) -> ToolResult:
        from src.anomaly import mask_alerts
        al = self.load("alerts", self.mode)
        if not len(al):
            return ToolResult("list_alerts", "异常预警", ["没有触发任何预警规则。"], None, self._source("异常检测"))
        a = al.copy()
        if store:
            a = a[a["store"] == store]
        if month:
            a = a[a["start"].str[:7] == month]
        else:                                        # 默认看数据最后一个月
            last = pd.to_datetime(al["end"]).max()
            a = a[pd.to_datetime(a["end"]) >= last - pd.Timedelta(days=31)]
        a = a[a["severity"].isin([severity] if severity in ("高", "中", "低") else ["高", "中"])]
        a = mask_alerts(a, self.mk.enabled).assign(_s=lambda x: x["severity"].map({"高": 0, "中": 1, "低": 2}))
        a = a.sort_values(["_s", "start"], ascending=[True, False])
        scope = f"{store or '所有门店'}，{month or '最近一个月'}"
        if not len(a):
            facts = [f"{scope}没有高、中级预警。"]
        else:
            facts = [f"{scope}共有 {len(a)} 条预警（高 {int((a['severity'] == '高').sum())} 条）。主要是："]
            for r in a.head(5).itertuples():
                facts.append(f"[{r.severity}] {r.store}｜{r.type}：{r.evidence}。建议：{r.to_check}")
        t = a[["start", "store", "type", "severity", "evidence", "to_check"]].rename(
            columns={"start": "开始", "store": "门店", "type": "类型", "severity": "严重程度",
                     "evidence": "证据", "to_check": "建议核查"})
        return ToolResult("list_alerts", "异常预警", facts, t, self._source("统计规则 + Isolation Forest"),
                          {"store": store, "month": month, "severity": severity})

    # ------------------------------------------------------------------ 工具 5：销量预测
    def sales_forecast(self, store: str | None = None) -> ToolResult:
        r = self.load("run_forecast", self.mode)
        fut = self.mk.apply(r.future.rename(columns={"forecast": "sales"}), ["sales"])
        if store and store in set(fut["store"]):
            fut = fut[fut["store"] == store]
        test = r.test.set_index("method").loc[r.chosen]
        tot = fut.groupby("store")["sales"].sum().sort_values(ascending=False)
        f = self.f
        d0, d1 = fut["date"].min(), fut["date"].max()
        facts = [f"预测 {pd.Timestamp(d0):%m-%d} ~ {pd.Timestamp(d1):%m-%d} 共 7 天，"
                 f"{store if store else f'{len(tot)} 家门店合计'} {f.money(tot.sum())}。",
                 f"使用的方法：{r.info['chosen_name']}（按验证期误差自动选出）。测试期误差 WAPE {test['WAPE']:.1%}，"
                 f"偏差 {test['Bias']:+.1%}（{'整体偏高，备货会略多' if test['Bias'] > 0 else '整体偏低，注意缺货'}）。"]
        if not store and len(tot) > 1:
            facts.append(f"预计销售最多的门店：{tot.index[0]}（{f.money(tot.iloc[0])}）。")
        t = fut.assign(date=pd.to_datetime(fut["date"]).dt.strftime("%m-%d")).pivot_table(
            index="store", columns="date", values="sales", aggfunc="sum").round(1).reset_index()
        return ToolResult("sales_forecast", "未来 7 天销售预测", facts, t.rename(columns={"store": "门店"}),
                          self._source(f"门店日销售额 → {r.info['chosen_name']}"), {"store": store})

    # ------------------------------------------------------------------ 工具 6：商品分类
    def product_abc(self) -> ToolResult:
        t = self.load("abc_table", self.mode)
        a = t[t["ABC"] == "A"]
        facts = [f"共 {len(t)} 个商品，A 类（贡献前 70% 销售额）{len(a)} 个：{'、'.join(a['product'].head(6))}"
                 f"{' 等' if len(a) > 6 else ''}。A 类合计占 {a['share'].sum():.0%}。"]
        az = t[t["class"].isin(["AZ", "AY"])]
        if len(az):
            facts.append(f"重要但销量波动较大的商品：{'、'.join(az['product'].head(5))}，备货要更灵活。")
        c = t[t["ABC"] == "C"]
        if len(c):
            facts.append(f"C 类长尾商品 {len(c)} 个，合计只占 {c['share'].sum():.0%}，可以考虑精简。")
        cols = ["product", "ABC", "XYZ", "class", "share", "建议"]
        return ToolResult("product_abc", "商品 ABC-XYZ 分类", facts,
                          t[cols].rename(columns={"product": "商品", "class": "分类", "share": "销售额占比"}),
                          self._source("商品日销售额 → ABC（累计贡献）+ XYZ（周销量波动）"))

    # ------------------------------------------------------------------ 工具 7：对账
    def reconciliation_status(self) -> ToolResult:
        if self.mode == D.SIM:
            return ToolResult("reconciliation_status", "多系统对账",
                              ["模拟数据只有一套系统，没有对账；真实数据模式下才能看收银、报表、库存之间的差异。"])
        r = self.load("real_reconciliation")
        rev = r["revenue"]
        bad = rev[rev["status_pnl"] == "需核查"]
        facts = [f"收银流水与月度报表收入：{len(rev)} 个门店-月份中，{len(bad)} 个差异超过 3%（需核查）。"
                 "收银额普遍高于报表收入，可能是外卖平台扣点、退款或团购手续费，待财务确认。"]
        cost = r["cost"]
        facts.append(f"销售成本与出库成本：{int((cost['status'] == '一致').sum())}/{len(cost)} 个一致。")
        inv = r["inventory"]
        unb = inv[inv["status"] != "平衡"]
        facts.append(f"库存公式（期初 + 入库 − 出库 … = 期末）：{len(inv) - len(unb)}/{len(inv)} 平衡"
                     + (f"，不平衡的集中在“{unb['kind'].mode().iloc[0]}”。" if len(unb) else "。"))
        t = rev[["alias", "month", "pct_pnl", "status_pnl", "note"]].rename(
            columns={"alias": "门店", "month": "月份", "pct_pnl": "差异比例", "status_pnl": "状态", "note": "备注"})
        return ToolResult("reconciliation_status", "多系统对账", facts, t,
                          self._source("收银流水 vs 月度损益表 vs 库存汇总"))

    # ------------------------------------------------------------------ 工具 8：数据范围
    def data_coverage(self) -> ToolResult:
        data, funcs = self.load("capability_report", self.mode)
        ok = funcs[funcs["状态"].isin(["可用", "已上线"])]["分析功能"].tolist()
        have = data[pd.to_numeric(data["记录数"], errors="coerce").fillna(0) > 0] if "记录数" in data else data
        facts = [f"已有数据：{'、'.join(have['数据'])}。",
                 f"门店 {len(self.stores())} 家，数据月份 {self.months()[0]} ~ {self.months()[-1]}。",
                 f"可以分析：{'、'.join(ok)}。"]
        return ToolResult("data_coverage", "数据范围", facts, data, self._source("数据能力检查"))

    def run(self, name: str, args: dict | None = None) -> ToolResult:
        if name not in TOOL_SPECS:
            raise ValueError(f"没有这个工具：{name}")
        allowed = TOOL_SPECS[name]["parameters"]["properties"]
        args = {k: v for k, v in (args or {}).items() if v not in (None, "") and k in allowed}  # 忽略多余参数
        r = getattr(self, name)(**args)
        r.masked = self.mk.enabled
        return r


_MONTH = {"type": "string", "description": "月份，格式 YYYY-MM；不填表示最近一个月"}
_STORE = {"type": "string", "description": "门店名称（使用系统里的门店别名）；不填表示全部门店"}
TOOL_SPECS: dict[str, dict] = {
    "kpi_overview": dict(description="某个月的整体经营概况：收入、毛利率、经营利润、环比和亏损门店",
                         parameters={"type": "object", "properties": {"month": _MONTH}}),
    "period_summary": dict(description="一段时间（季度、上半年、下半年、全年或任意起止月份）的合计经营情况：收入、毛利率、"
                                       "经营利润、最好和最差的月份、亏损月份、门店表现。问多个月份时优先用它，不要逐月调用 kpi_overview",
                           parameters={"type": "object", "properties": {
                               "start_month": {"type": "string", "description": "开始月份 YYYY-MM"},
                               "end_month": {"type": "string", "description": "结束月份 YYYY-MM"}}}),
    "store_ranking": dict(description="某个月按指标给门店排名",
                          parameters={"type": "object", "properties": {
                              "month": _MONTH,
                              "metric": {"type": "string", "enum": list(METRICS), "description": "排名指标"}}}),
    "explain_profit_change": dict(description="解释某个月经营利润为什么变化：拆成收入、毛利率、费用三部分，并列出相关预警",
                                  parameters={"type": "object", "properties": {"month": _MONTH, "store": _STORE}}),
    "list_alerts": dict(description="列出经营异常预警（销量下降、成本上涨、毛利率下降、损耗、对账差异等）",
                        parameters={"type": "object", "properties": {
                            "store": _STORE, "month": _MONTH,
                            "severity": {"type": "string", "enum": ["高", "中", "低"]}}}),
    "sales_forecast": dict(description="未来 7 天的门店销售额预测，以及预测误差（WAPE）和偏差",
                           parameters={"type": "object", "properties": {"store": _STORE}}),
    "product_abc": dict(description="商品 ABC-XYZ 分类：主力商品、波动大的商品、长尾商品",
                        parameters={"type": "object", "properties": {}}),
    "reconciliation_status": dict(description="收银、财务报表、库存三套数据的对账结果（仅真实数据）",
                                  parameters={"type": "object", "properties": {}}),
    "data_coverage": dict(description="现在有哪些数据、覆盖哪些月份和门店、能做哪些分析",
                          parameters={"type": "object", "properties": {}}),
}


def parse_month(text: str, months: list[str]) -> str | None:
    """从问题里找月份：支持 2026-09、2026年9月、9月。只返回数据里存在的月份。"""
    m = re.search(r"(20\d{2})\s*[-年/.]\s*(\d{1,2})", text)
    if m:
        k = f"{m.group(1)}-{int(m.group(2)):02d}"
        return k if k in months else k
    m = re.search(r"(?<!\d)(\d{1,2})\s*月", text)
    if m:
        hit = [x for x in months if x.endswith(f"-{int(m.group(1)):02d}")]
        return hit[-1] if hit else None
    if "上个月" in text or "上月" in text:
        return months[-2] if len(months) > 1 else None
    return None


def parse_period(text: str, months: list[str]) -> tuple[str, str] | None:
    """识别区间：2026上半年 / 下半年 / 第二季度 / Q3 / 全年 / 3月到5月。没有年份时用数据里最近的年份。"""
    if not months:
        return None
    y = re.search(r"(20\d{2})\s*年?", text)
    year = y.group(1) if y else months[-1][:4]
    if "上半年" in text:
        return f"{year}-01", f"{year}-06"
    if "下半年" in text:
        return f"{year}-07", f"{year}-12"
    q = re.search(r"(?:第\s*([一二三四1-4])\s*季度|[Qq]\s*([1-4]))", text)
    if q:
        n = "一二三四".find(q.group(1)) + 1 if q.group(1) and q.group(1) in "一二三四" else int(q.group(1) or q.group(2))
        return f"{year}-{3 * n - 2:02d}", f"{year}-{3 * n:02d}"
    if "全年" in text or "一整年" in text or re.search(r"20\d{2}\s*年(?!\s*\d)", text) and "月" not in text:
        return f"{year}-01", f"{year}-12"
    r = re.search(r"(\d{1,2})\s*月?\s*(?:到|至|-|~|—)\s*(\d{1,2})\s*月", text)
    if r:
        return f"{year}-{int(r.group(1)):02d}", f"{year}-{int(r.group(2)):02d}"
    if "过去一年" in text or "近一年" in text or "这一年" in text:
        return months[max(0, len(months) - 12)], months[-1]
    return None


def parse_store(text: str, stores: list[str]) -> str | None:
    for s in sorted(stores, key=len, reverse=True):
        if s in text:
            return s
    return None
