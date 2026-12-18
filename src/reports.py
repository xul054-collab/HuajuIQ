"""按岗位视角生成月度经营报告（管理层 / 店长 / 财务 / 采购与供应链）。

原则：
- 只写有数据支撑的内容；这个月缺哪类数据，就在报告里写明“缺少什么”，不编造；
- 所有数字都来自数据库的计算结果；门店一律用代号；
- 同一份内容生成两个版本：内部版（真实金额）和脱敏版（金额换算成指数、隐藏小票数等规模信息）；
- 报告正文不含生成时间，这样数据没变时内容完全相同，不会产生重复版本。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

import config
from src.dashboard_data import Masker, real_masker
from src.real.reconcile import POSSIBLE_REASONS, build_reconciliation

ROLES = ["管理层", "店长", "财务", "采购与供应链"]


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
class Ctx:
    """一次报告生成所需的数据（每月只查一次数据库）。"""

    def __init__(self, db: Path):
        self.db = Path(db)
        con = sqlite3.connect(f"{self.db.resolve().as_uri()}?mode=ro", uri=True)
        try:
            q = lambda sql: pd.read_sql(sql, con)  # noqa: E731
            self.stores = q("SELECT store_id, alias, store_type FROM stores")
            self.pos_m = q("""SELECT p.store_id, substr(p.business_date,1,7) AS month, s.alias, s.store_type,
                                SUM(p.net_amount) AS sales, COUNT(DISTINCT p.ticket_key) AS tickets,
                                COUNT(DISTINCT p.business_date) AS days,
                                SUM(CASE WHEN p.channel='外卖' THEN p.net_amount ELSE 0 END) AS takeaway,
                                SUM(CASE WHEN p.is_groupbuy=1 THEN p.net_amount ELSE 0 END) AS groupbuy,
                                SUM(CASE WHEN p.is_refund=1 THEN 1 ELSE 0 END) AS refunds
                              FROM pos_sales p JOIN stores s USING (store_id) GROUP BY p.store_id, month""")
            self.pos_dow = q("""SELECT store_id, substr(business_date,1,7) AS month, business_date,
                                  SUM(net_amount) AS sales FROM pos_sales GROUP BY store_id, business_date""")
            self.pos_prod = q("""SELECT p.store_id, substr(p.business_date,1,7) AS month, s.store_type,
                                   p.product_name, SUM(p.net_amount) AS sales
                                 FROM pos_sales p JOIN stores s USING (store_id)
                                 GROUP BY p.store_id, month, p.product_name""")
            self.pnl = q("SELECT * FROM v_direct_pnl_month")
            self.pnl_lines = q("SELECT * FROM store_pnl_monthly")
            self.inv = q("SELECT * FROM store_inventory_monthly")
            self.ws = q("""SELECT w.*, s.alias FROM wholesale_sales w LEFT JOIN stores s USING (store_id)""")
            self.ws["month"] = self.ws["doc_date"].str[:7]
            self.max_date = con.execute("SELECT MAX(business_date) FROM pos_sales").fetchone()[0]
        finally:
            con.close()
        self.recon = build_reconciliation(self.db)
        from src.anomaly import detect_real
        self.alerts = detect_real(self.db)
        self.alias = dict(zip(self.stores["store_id"], self.stores["alias"]))

    def month_last_date(self, month: str) -> str | None:
        """这个月收银数据的最后一天。报告只写本月的日期，这样以后上传新月份时，旧月份的报告内容不变。"""
        d = self.pos_dow.loc[self.pos_dow["month"] == month, "business_date"]
        return d.max() if len(d) else None

    def months(self) -> list[str]:
        ms = set(self.pos_m["month"]) | set(self.pnl["month"]) | set(self.inv["month"]) | set(self.ws["month"])
        return sorted(m for m in ms if isinstance(m, str))

    def has(self, month: str) -> dict[str, bool]:
        return {"收银流水": (self.pos_m["month"] == month).any(),
                "经营报表（损益）": (self.pnl["month"] == month).any() and (self.pnl.loc[self.pnl["month"] == month, "revenue"] > 0).any(),
                "门店库存与成本": (self.inv["month"] == month).any(),
                "批发销售": (self.ws["month"] == month).any()}


def prev_month(m: str) -> str:
    return (pd.Period(m, "M") - 1).strftime("%Y-%m")


class Fmt:
    def __init__(self, mk: Masker):
        self.mk = mk

    def money(self, v) -> str:
        if v is None or pd.isna(v):
            return "—"
        return f"{v / self.mk.base * 100:,.1f}" if self.mk.enabled else f"¥{v:,.0f}"

    def unit_money(self, v) -> str:
        """单店、单天、单张小票这类小金额：脱敏时不显示（换算成指数后没有意义），只保留环比。"""
        if self.mk.enabled:
            return "（已隐藏）"
        return "—" if v is None or pd.isna(v) else f"¥{v:,.1f}"

    def count(self, v) -> str:
        return "（已隐藏）" if self.mk.enabled else ("—" if pd.isna(v) else f"{v:,.0f}")

    @staticmethod
    def pct(v, signed=False) -> str:
        if v is None or pd.isna(v) or np.isinf(v):
            return "—"
        return f"{v:+.1%}" if signed else f"{v:.1%}"

    @staticmethod
    def change(cur, prev) -> str:
        if prev is None or pd.isna(prev) or prev <= 0 or cur is None or pd.isna(cur):
            return "—"
        return f"{(cur - prev) / prev:+.1%}"


def md_table(df: pd.DataFrame) -> str:
    if df is None or not len(df):
        return "（无数据）"
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(str(v) for v in r) + " |" for r in df.itertuples(index=False)]
    return "\n".join(lines)


def header(title: str, month: str, ctx: Ctx, f: Fmt) -> list[str]:
    has = ctx.has(month)
    have = "、".join(k for k, v in has.items() if v) or "无"
    lack = "、".join(k for k, v in has.items() if not v)
    lines = [f"# {title}（{month}）", "",
             f"- 数据来源：经授权的公司内部数据；门店均为代号{'；**金额已指数化（首月直营门店收银总额 = 100）**' if f.mk.enabled else ''}",
             f"- 本月已有数据：{have}" + (f"；缺少：{lack}（相关部分不出现在本报告中）" if lack else ""),
             f"- 本月收银数据截至：{ctx.month_last_date(month) or '（本月无收银数据）'}", ""]
    return lines


FOOTER = ["", "---", "*说明：以上为管理分析口径，不替代正式会计报表。“需关注/待核查”是线索而不是结论，需要结合门店实际情况判断。*"]


# ---------------------------------------------------------------------------
# 1. 管理层
# ---------------------------------------------------------------------------
def report_management(ctx: Ctx, month: str, f: Fmt) -> str:
    L = header("管理层月度经营报告", month, ctx, f)
    pm, pv = ctx.pos_m[ctx.pos_m["month"] == month], ctx.pos_m[ctx.pos_m["month"] == prev_month(month)]
    L += ["## 一、核心指标", ""]
    rows = []
    for t in ("直营", "加盟"):
        cur, prv = pm[pm["store_type"] == t]["sales"].sum(), pv[pv["store_type"] == t]["sales"].sum()
        if cur:
            rows.append((f"{t}门店收银销售额", f.money(cur), f.change(cur, prv), f"{(pm['store_type'] == t).sum()} 家门店"))
    pnl = ctx.pnl[(ctx.pnl["month"] == month) & (ctx.pnl["revenue"] > 0)]
    if len(pnl):
        rev, gp, op = pnl["revenue"].sum(), pnl["gross_profit"].sum(), pnl["operating_profit"].sum()
        rows += [("直营经营报表收入", f.money(rev), f.change(rev, ctx.pnl[ctx.pnl["month"] == prev_month(month)]["revenue"].sum()), ""),
                 ("直营毛利率", f.pct(gp / rev), "", ""), ("直营经营利润", f.money(op), "", f"利润率 {f.pct(op / rev)}")]
    ws = ctx.ws[(ctx.ws["month"] == month) & (ctx.ws["customer_type"] == "加盟")]
    if len(ws):
        wrev, wcost = ws["amount_incl_tax"].sum(), ws["cost_amount"].sum()
        wprev = ctx.ws[(ctx.ws["month"] == prev_month(month)) & (ctx.ws["customer_type"] == "加盟")]["amount_incl_tax"].sum()
        rows.append(("加盟批发收入（含税）", f.money(wrev), f.change(wrev, wprev), f"毛利率 {f.pct(1 - wcost / wrev)}（含税口径）"))
    L += [md_table(pd.DataFrame(rows, columns=["指标", "本月", "环比", "备注"])), ""]

    d = pm[pm["store_type"] == "直营"].merge(pv[["store_id", "sales"]], on="store_id", how="left", suffixes=("", "_prev"))
    if len(d):
        d = d.merge(pnl[["store_id", "operating_profit", "revenue"]], on="store_id", how="left")
        t = pd.DataFrame({"门店": d["alias"], "收银销售额": d["sales"].map(f.money),
                          "环比": [f.change(a, b) for a, b in zip(d["sales"], d["sales_prev"])],
                          "经营利润率": [f.pct(a / b) if pd.notna(a) and b else "—" for a, b in zip(d["operating_profit"], d["revenue"])]})
        L += ["## 二、直营门店表现", "", md_table(t), ""]

    L += ["## 三、需要关注", ""]
    alerts = []
    for r in d.itertuples() if len(d) else []:
        if pd.notna(r.sales_prev) and r.sales_prev > 0 and (r.sales - r.sales_prev) / r.sales_prev < -0.10:
            alerts.append(f"- {r.alias} 收银销售额环比下降 {f.change(r.sales, r.sales_prev)}，建议核查客流、营业天数和周边变化")
    rec = ctx.recon["revenue"]
    n = int(((rec["month"] == month) & ((rec["status_pnl"] == "需核查") | (rec["status_inv"] == "需核查"))).sum())
    if n:
        alerts.append(f"- 收入对账有 {n} 家门店差额 >3%（{POSSIBLE_REASONS}）")
    inv = ctx.recon["inventory"]
    nb = int(((inv["month"] == month) & (inv["status"] == "不平衡")).sum())
    if nb:
        alerts.append(f"- 库存恒等式有 {nb} 处不平衡（详见财务报告）")
    L += alerts or ["- 本月没有触发预设的关注规则"]
    al = ctx.alerts
    if len(al):
        m = al[(al["start"].str[:7] == month) & al["severity"].isin(["高", "中"])
               & ~al["type"].isin(["对账差异", "库存不平衡"])]                       # 这两类上面已经写过
        if len(m):
            L += ["", "**异常预警（高、中）**", ""]
            for r in m.head(8).itertuples():
                ev = r.evidence if not (f.mk.enabled and r.unit == "amount" and "¥" in r.evidence) else "（金额已隐藏）"
                L.append(f"- [{r.severity}] {r.store}｜{r.type}：{ev}。建议：{r.to_check}")
    return "\n".join(L + FOOTER) + "\n"


# ---------------------------------------------------------------------------
# 2. 店长（每家直营门店一份）
# ---------------------------------------------------------------------------
def report_store(ctx: Ctx, month: str, store_id: str, f: Fmt) -> str:
    alias = ctx.alias[store_id]
    L = header(f"店长月度报告 · {alias}", month, ctx, f)
    cur = ctx.pos_m[(ctx.pos_m["month"] == month) & (ctx.pos_m["store_id"] == store_id)]
    prv = ctx.pos_m[(ctx.pos_m["month"] == prev_month(month)) & (ctx.pos_m["store_id"] == store_id)]
    if len(cur):
        c = cur.iloc[0]
        p = prv.iloc[0] if len(prv) else None
        g = lambda col: None if p is None else p[col]  # noqa: E731
        rows = [("收银销售额", f.money(c.sales), f.change(c.sales, g("sales"))),
                ("营业天数", f"{c.days}", ""),
                ("日均销售额", f.unit_money(c.sales / c.days), f.change(c.sales / c.days, None if p is None else p.sales / p.days)),
                ("小票数", f.count(c.tickets), "—" if f.mk.enabled else f.change(c.tickets, g("tickets"))),
                ("客单价", f.unit_money(c.sales / c.tickets), f.change(c.sales / c.tickets, None if p is None else p.sales / p.tickets)),
                ("外卖占比", f.pct(c.takeaway / c.sales), ""), ("团购占比", f.pct(c.groupbuy / c.sales), ""),
                ("退款笔数", f.count(c.refunds), "")]
        L += ["## 一、销售", "", md_table(pd.DataFrame(rows, columns=["指标", "本月", "环比"])), ""]

        dd = ctx.pos_dow[(ctx.pos_dow["store_id"] == store_id) & (ctx.pos_dow["month"] == month)].copy()
        dd["dow"] = pd.to_datetime(dd["business_date"]).dt.day_of_week
        by = dd.groupby("dow")["sales"].mean()
        names = "一二三四五六日"
        if len(by):
            avg = by.mean()
            L += ["## 二、星期规律", "",
                  f"- 日均销售最高：周{names[by.idxmax()]}（比一周平均高 {by.max() / avg - 1:.0%}）；"
                  f"最低：周{names[by.idxmin()]}（比一周平均低 {1 - by.min() / avg:.0%}）",
                  f"- 周末日均比工作日{'高' if by[by.index >= 5].mean() >= by[by.index < 5].mean() else '低'} "
                  f"{abs(by[by.index >= 5].mean() / by[by.index < 5].mean() - 1):.0%}，可据此安排排班和备货", ""]
        top = (ctx.pos_prod[(ctx.pos_prod["store_id"] == store_id) & (ctx.pos_prod["month"] == month)]
               .sort_values("sales", ascending=False).head(5))
        if len(top):
            t = pd.DataFrame({"商品": top["product_name"], "销售额": top["sales"].map(f.money),
                              "占本店销售": (top["sales"] / c.sales).map(f.pct)})
            L += ["## 三、热销商品 Top 5", "", md_table(t), ""]
    else:
        L += ["## 一、销售", "", "本月没有这家门店的收银数据。", ""]

    pnl = ctx.pnl[(ctx.pnl["month"] == month) & (ctx.pnl["store_id"] == store_id) & (ctx.pnl["revenue"] > 0)]
    if len(pnl):
        r = pnl.iloc[0]
        rows = [("收入（经营报表口径）", f.money(r.revenue)), ("毛利率", f.pct(r.gross_profit / r.revenue)),
                ("人工占收入", f.pct(r.labor / r.revenue)), ("租金占收入", f.pct(r.rent / r.revenue)),
                ("经营利润", f.money(r.operating_profit)), ("经营利润率", f.pct(r.operating_profit / r.revenue))]
        L += ["## 四、门店损益", "", md_table(pd.DataFrame(rows, columns=["指标", "本月"])), ""]
    inv = ctx.inv[(ctx.inv["month"] == month) & (ctx.inv["store_id"] == store_id) & (ctx.inv["kind"] == "商品")]
    if len(inv):
        r = inv.iloc[0]
        L += ["## 五、库存与损耗（商品）", "",
              md_table(pd.DataFrame([("期初", f.money(r.opening_amount)), ("本月入库", f.money(r.inbound_amount)),
                                     ("出库成本", f.money(r.outbound_cost)), ("期末盘点", f.money(r.count_amount)),
                                     ("赠品 + 试吃 + 报损", f.money(np.nansum([r.gift_amount, r.tasting_amount, r.waste_amount])))],
                                    columns=["项目", "金额"])), ""]
    rec = ctx.recon["revenue"]
    rr = rec[(rec["month"] == month) & (rec["store_id"] == store_id)]
    if len(rr) and rr.iloc[0]["status_pnl"] not in ("一致", "缺少对比数据"):
        L += ["## 六、对账提示", "",
              f"- 收银实收与经营报表收入差额 {f.pct(rr.iloc[0]['pct_pnl'], True)}（{rr.iloc[0]['status_pnl']}），{POSSIBLE_REASONS}", ""]
    return "\n".join(L + FOOTER) + "\n"


# ---------------------------------------------------------------------------
# 3. 财务
# ---------------------------------------------------------------------------
def report_finance(ctx: Ctx, month: str, f: Fmt) -> str:
    L = header("财务月度报告", month, ctx, f)
    pnl = ctx.pnl[(ctx.pnl["month"] == month) & (ctx.pnl["revenue"] > 0)].copy()
    if len(pnl):
        pnl["alias"] = pnl["store_id"].map(ctx.alias)
        t = pd.DataFrame({"门店": pnl["alias"], "收入": pnl["revenue"].map(f.money),
                          "毛利率": (pnl["gross_profit"] / pnl["revenue"]).map(f.pct),
                          "经营费用": pnl["opex"].map(f.money), "经营利润": pnl["operating_profit"].map(f.money),
                          "经营利润率": (pnl["operating_profit"] / pnl["revenue"]).map(f.pct)})
        rev = pnl["revenue"].sum()
        t = t.reset_index(drop=True)          # 先重新编号，否则“合计”行可能覆盖掉某家门店
        t.loc[len(t)] = ["合计", f.money(rev), f.pct(pnl["gross_profit"].sum() / rev), f.money(pnl["opex"].sum()),
                         f.money(pnl["operating_profit"].sum()), f.pct(pnl["operating_profit"].sum() / rev)]
        L += ["## 一、直营门店损益", "", md_table(t), ""]
        lines = ctx.pnl_lines[(ctx.pnl_lines["month"] == month) & (ctx.pnl_lines["section"] == "销售费用")
                              & (ctx.pnl_lines["line_item"] != "小计")]
        top = lines.groupby("line_item")["amount"].sum().sort_values(ascending=False).head(6)
        if len(top):
            L += ["## 二、主要费用项目（直营合计）", "",
                  md_table(pd.DataFrame({"费用项目": top.index, "金额": top.map(f.money).values,
                                         "占收入": (top / rev).map(f.pct).values})), ""]
    else:
        L += ["## 一、直营门店损益", "", "本月没有经营报表数据，无法计算利润。", ""]

    rec = ctx.recon["revenue"]
    rr = rec[rec["month"] == month]
    if len(rr):
        t = pd.DataFrame({"门店": rr["alias"], "收银实收": rr["net_amount"].map(f.money),
                          "经营报表收入": rr["revenue"].map(f.money), "差额率": rr["pct_pnl"].map(lambda v: f.pct(v, True)),
                          "状态": rr["status_pnl"], "成本汇总表差额率": rr["pct_inv"].map(lambda v: f.pct(v, True)),
                          "状态②": rr["status_inv"]})
        L += ["## 三、收入对账", "", md_table(t), "", f"> {POSSIBLE_REASONS}", ""]
    inv = ctx.recon["inventory"]
    ii = inv[inv["month"] == month]
    if len(ii):
        bad = ii[ii["status"] == "不平衡"]
        L += ["## 四、库存恒等式", "",
              f"共检查 {len(ii)} 项，{len(bad)} 项不平衡。" + ("" if not len(bad) else " 不平衡明细：")]
        if len(bad):
            L += ["", md_table(pd.DataFrame({"门店": bad["alias"], "类别": bad["kind"], "差额": bad["diff"].map(f.money)}))]
        L += [""]
    return "\n".join(L + FOOTER) + "\n"


# ---------------------------------------------------------------------------
# 4. 采购与供应链
# ---------------------------------------------------------------------------
def report_supply(ctx: Ctx, month: str, f: Fmt) -> str:
    L = header("采购与供应链月度报告", month, ctx, f)
    ws = ctx.ws[(ctx.ws["month"] == month) & (ctx.ws["customer_type"] == "加盟")]
    if len(ws):
        rev, cost = ws["amount_incl_tax"].sum(), ws["cost_amount"].sum()
        prev = ctx.ws[(ctx.ws["month"] == prev_month(month)) & (ctx.ws["customer_type"] == "加盟")]["amount_incl_tax"].sum()
        L += ["## 一、加盟批发", "",
              md_table(pd.DataFrame([("批发收入（含税）", f.money(rev), f.change(rev, prev)),
                                     ("出库成本", f.money(cost), ""), ("毛利率（含税口径）", f.pct(1 - cost / rev), ""),
                                     ("进货的加盟店", f"{ws['store_id'].nunique()} 家", "")], columns=["指标", "本月", "环比"])), ""]
        items = ws.groupby("item_name")["amount_incl_tax"].sum().sort_values(ascending=False).head(10)
        L += ["### 批发金额前 10 的存货", "",
              md_table(pd.DataFrame({"存货": items.index, "金额": items.map(f.money).values,
                                     "占比": (items / rev).map(f.pct).values})), ""]
        cust = ws.groupby("alias")["amount_incl_tax"].sum().sort_values(ascending=False).head(10)
        L += ["### 进货金额前 10 的加盟店", "",
              md_table(pd.DataFrame({"加盟店": cust.index, "进货金额": cust.map(f.money).values})), ""]
    inv = ctx.inv[(ctx.inv["month"] == month) & (ctx.inv["kind"] == "商品")]
    if len(inv):
        t = pd.DataFrame({"门店": inv["store_id"].map(ctx.alias), "期初": inv["opening_amount"].map(f.money),
                          "入库": inv["inbound_amount"].map(f.money), "出库成本": inv["outbound_cost"].map(f.money),
                          "期末盘点": inv["count_amount"].map(f.money),
                          "库存周转（出库/平均库存）": [f"{o / ((a + c) / 2):.1f} 次" if (a + c) else "—" for o, a, c in
                                         zip(inv["outbound_cost"], inv["opening_amount"], inv["count_amount"])]})
        L += ["## 二、直营门店库存", "", md_table(t), ""]
    prod = ctx.pos_prod[(ctx.pos_prod["month"] == month) & (ctx.pos_prod["store_type"] == "直营")]
    if len(prod):
        p = prod.groupby("product_name")["sales"].sum().sort_values(ascending=False)
        top = p.head(8)
        L += ["## 三、直营门店热销商品（备货参考）", "",
              md_table(pd.DataFrame({"商品": top.index, "销售额": top.map(f.money).values,
                                     "累计占比": (top.cumsum() / p.sum()).map(f.pct).values})), "",
              "*这些商品贡献了大部分销售额，应优先保证不断货。*", ""]
    return "\n".join(L + FOOTER) + "\n"


# ---------------------------------------------------------------------------
# 批量生成并存档
# ---------------------------------------------------------------------------
def generate_all(db: Path = config.REAL_DB_PATH, history_db: Path = config.REAL_HISTORY_DB,
                 report_dir: Path = config.REAL_REPORT_DIR) -> pd.DataFrame:
    """为每个有数据的月份、每个岗位生成报告并存档。返回本次结果（新版本 / 无变化）。"""
    from src import history
    ctx = Ctx(db)
    f_int, f_mask = Fmt(Masker(False)), Fmt(real_masker(True, db))
    direct = ctx.stores[ctx.stores["store_type"] == "直营"]["store_id"].tolist()
    jobs = []
    for m in ctx.months():
        jobs += [("管理层", "全公司", lambda f, m=m: report_management(ctx, m, f), m),
                 ("财务", "全公司", lambda f, m=m: report_finance(ctx, m, f), m),
                 ("采购与供应链", "全公司", lambda f, m=m: report_supply(ctx, m, f), m)]
        active = set(ctx.pos_m[ctx.pos_m["month"] == m]["store_id"]) | set(
            ctx.pnl[(ctx.pnl["month"] == m) & (ctx.pnl["revenue"] > 0)]["store_id"])
        for sid in direct:
            if sid in active:
                jobs.append(("店长", ctx.alias[sid], lambda f, m=m, sid=sid: report_store(ctx, m, sid, f), m))
    out = []
    for role, scope, fn, m in jobs:
        v, new = history.save_report(history_db, report_dir, m, role, scope, fn(f_int), fn(f_mask))
        out.append((m, role, scope, v, "新版本" if new else "无变化"))
    return pd.DataFrame(out, columns=["月份", "岗位", "范围", "版本", "结果"])


if __name__ == "__main__":
    res = generate_all()
    print(res.groupby(["结果"]).size().to_string())
    print(f"[reports] 已存档 → {config.REAL_REPORT_DIR}")
