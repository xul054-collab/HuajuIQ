"""经营异常检测：先用可解释的统计规则，再用 Isolation Forest 找“多指标组合”的异常。

每条预警都包含：期间、门店/对象、指标、当期值、比较基准、变化幅度、严重程度、触发规则、
证据说明和待核查事项。预警是需要核查的线索，不是违规、舞弊或经营失败的证据。

规则一览（阈值都写在这里，方便解释和调整）：
  销量下降      门店周销售额 < 前 4 周中位数的 75%（< 60% 为“高”）
  单日骤降      门店日销售额 < 前 4 个同星期几中位数的 50%
  成本上涨      商品月均进货单价比上月上涨 > 10%（> 20% 为“高”）
  损耗率过高    门店周损耗率 > 前 8 周中位数的 2 倍，且至少高 2 个百分点
  毛利率下降    门店/公司月毛利率比上月下降 > 5 个百分点（> 8 为“高”）
  收入增长但利润下降   月收入环比增长、经营利润却下降
  费用占比上升  某项费用占收入比例的变化，比其他门店同期变化的中位数多 1.5 个百分点以上（双重差分思路，剔除季节共同影响）
  对账差异 / 库存不平衡   直接引用对账模块的“需核查”和“不平衡”结果（仅真实数据）
  多指标异常    Isolation Forest，约 1% 的门店-日被标记，并指出偏离最大的指标
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

import config

COLUMNS = ["start", "end", "store_id", "store", "object", "type", "metric", "observed", "baseline", "change",
           "unit", "severity", "rule", "evidence", "to_check"]
SEVERITY_ORDER = {"高": 0, "中": 1, "低": 2}
TO_CHECK = {
    "销量下降": "核查当周是否闭店、装修、周边施工、系统漏传数据；对比附近门店同期表现",
    "单日骤降": "核查当天是否闭店、停电、系统故障或数据漏传",
    "销量异常上升": "核查是否有促销、团购活动或大客户订单；注意备货是否跟上",
    "成本上涨": "核查供应商报价、采购批次和合同价；评估是否需要调整售价或换供应商",
    "损耗率过高": "核查冷柜/设备温度记录、进货量是否过多、临期商品处理流程",
    "毛利率下降": "核查促销折扣力度、进货价格变化、商品结构变化",
    "收入增长但利润下降": "拆解利润下降来源：折扣、进价、费用；评估促销是否值得",
    "费用占比上升": "核查排班与人员变动、租金或合同调整、一次性费用",
    "多指标异常": "多个指标组合起来不寻常，建议结合当天的经营记录核查",
}
NOTE = "预警是需要核查的线索，不是违规、舞弊或经营失败的证据。"


def _alert(**kw) -> dict:
    kw.setdefault("to_check", TO_CHECK.get(kw.get("type"), ""))
    return kw


def _finish(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=COLUMNS) if rows else pd.DataFrame(columns=COLUMNS)
    if len(df):
        df["_sev"] = df["severity"].map(SEVERITY_ORDER)
        df = df.sort_values(["start", "_sev"], ascending=[False, True]).drop(columns="_sev").reset_index(drop=True)
    return df


# ---------------------------------------------------------------------------
# 通用规则（输入是普通的 DataFrame，模拟数据和真实数据共用）
# ---------------------------------------------------------------------------
def rule_weekly_sales(daily: pd.DataFrame, names: dict, holidays: set[str] = frozenset()) -> list[dict]:
    """daily: store_id, date, y。只比较完整的自然周（周一到周日）。"""
    d = daily.copy()
    d["date"] = pd.to_datetime(d["date"])
    d["week"] = d["date"] - pd.to_timedelta(d["date"].dt.day_of_week, unit="D")
    w = d.groupby(["store_id", "week"]).agg(y=("y", "sum"), days=("date", "nunique")).reset_index()
    w = w[w["days"] == 7].sort_values(["store_id", "week"])
    w["base"] = w.groupby("store_id")["y"].transform(lambda s: s.shift(1).rolling(4, min_periods=3).median())
    w = w.dropna(subset=["base"])
    w = w[w["base"] > 0]
    w["ratio"] = w["y"] / w["base"]
    out = []
    for r in w.itertuples():
        end = r.week + pd.Timedelta(days=6)
        hol = any(str(x.date()) in holidays for x in pd.date_range(r.week, end))
        note = "（当周有节假日，可能是正常波动）" if hol else ""
        if r.ratio < 0.75:
            out.append(_alert(start=str(r.week.date()), end=str(end.date()), store_id=r.store_id, store=names.get(r.store_id),
                              object="门店", type="销量下降", metric="周销售额", observed=r.y, baseline=r.base,
                              change=r.ratio - 1, unit="amount",
                              severity="低" if hol else ("高" if r.ratio < 0.6 else "中"),
                              rule="周销售额 < 前4周中位数的 75%",
                              evidence=f"当周销售额为前 4 周中位数的 {r.ratio:.0%}{note}"))
        elif r.ratio > 1.5:
            out.append(_alert(start=str(r.week.date()), end=str(end.date()), store_id=r.store_id, store=names.get(r.store_id),
                              object="门店", type="销量异常上升", metric="周销售额", observed=r.y, baseline=r.base,
                              change=r.ratio - 1, unit="amount", severity="低", rule="周销售额 > 前4周中位数的 150%",
                              evidence=f"当周销售额为前 4 周中位数的 {r.ratio:.0%}{note}"))
    return out


def rule_daily_drop(daily: pd.DataFrame, names: dict, stores: set | None = None) -> list[dict]:
    d = daily.copy()
    d["date"] = pd.to_datetime(d["date"])
    if stores is not None:
        d = d[d["store_id"].isin(stores)]
    d = d.sort_values(["store_id", "date"])
    d["dow"] = d["date"].dt.day_of_week
    d["base"] = d.groupby(["store_id", "dow"])["y"].transform(lambda s: s.shift(1).rolling(4, min_periods=3).median())
    d = d.dropna(subset=["base"])
    d = d[(d["base"] > 0) & (d["y"] < 0.5 * d["base"])]
    return [_alert(start=str(r.date.date()), end=str(r.date.date()), store_id=r.store_id, store=names.get(r.store_id),
                   object="门店", type="单日骤降", metric="日销售额", observed=r.y, baseline=r.base,
                   change=r.y / r.base - 1, unit="amount", severity="中", rule="日销售额 < 前4个同星期几中位数的 50%",
                   evidence=f"当天销售额只有平时同一星期几的 {r.y / r.base:.0%}") for r in d.itertuples()]


def rule_unit_cost(cost: pd.DataFrame, min_qty: float = 5) -> list[dict]:
    """cost: item, item_name, unit, month, qty, cost_amount → 月均单价与上月比较。
    必须按“商品 + 计量单位”分别计算：同一商品可能有时按“件”、有时按“KG”出库，混在一起单价会失真。
    两个月的数量都要达到 min_qty，避免零星小单造成误报。"""
    if "unit" not in cost:
        cost = cost.assign(unit="")
    c = cost.groupby(["item", "item_name", "unit", "month"], as_index=False)[["qty", "cost_amount"]].sum()
    c = c[c["qty"] >= min_qty].sort_values(["item", "unit", "month"])
    c["unit_cost"] = c["cost_amount"] / c["qty"]
    g = c.groupby(["item", "unit"])
    c["prev"], c["prev_month"] = g["unit_cost"].shift(1), g["month"].shift(1)
    c = c.dropna(subset=["prev"])
    # 只和紧挨着的上一个月比较（中间断了月份就不比）
    c = c[c.apply(lambda r: (pd.Period(r.month, "M") - pd.Period(r.prev_month, "M")).n == 1, axis=1)]
    c["chg"] = c["unit_cost"] / c["prev"] - 1
    out = []
    for r in c[c["chg"] > 0.10].itertuples():
        end = str(pd.Period(r.month, "M").end_time.date())
        label = f"{r.item_name}（按{r.unit}）" if r.unit else r.item_name
        out.append(_alert(start=f"{r.month}-01", end=end, store_id="ALL", store="全公司", object=label,
                          type="成本上涨", metric="月均进货单价", observed=r.unit_cost, baseline=r.prev, change=r.chg,
                          unit="unit_cost", severity="高" if r.chg > 0.20 else "中", rule="月均单价比上月上涨 > 10%",
                          evidence=f"{label} 月均单价 {r.unit_cost:,.2f}，上月 {r.prev:,.2f}，上涨 {r.chg:.0%}"
                                   + ("（涨幅异常大，可能是录入或单位问题，请先核对数据）" if r.chg > 1 else "")))
    return out


def rule_waste_weekly(waste: pd.DataFrame, names: dict) -> list[dict]:
    """waste: store_id, date, waste_qty, available_qty（按日）→ 门店周损耗率与前 8 周中位数比较。"""
    w = waste.copy()
    w["date"] = pd.to_datetime(w["date"])
    w["week"] = w["date"] - pd.to_timedelta(w["date"].dt.day_of_week, unit="D")
    g = w.groupby(["store_id", "week"])[["waste_qty", "available_qty"]].sum().reset_index()
    g["rate"] = g["waste_qty"] / g["available_qty"]
    g = g.sort_values(["store_id", "week"])
    g["base"] = g.groupby("store_id")["rate"].transform(lambda s: s.shift(1).rolling(8, min_periods=4).median())
    g = g.dropna(subset=["base"])
    hit = g[(g["rate"] > 2 * g["base"]) & (g["rate"] - g["base"] > 0.02)]
    return [_alert(start=str(r.week.date()), end=str((r.week + pd.Timedelta(days=6)).date()), store_id=r.store_id,
                   store=names.get(r.store_id), object="门店（鲜品）", type="损耗率过高", metric="周损耗率",
                   observed=r.rate, baseline=r.base, change=r.rate / r.base - 1, unit="pct",
                   severity="高" if r.rate > 3 * r.base else "中", rule="周损耗率 > 前8周中位数的 2 倍",
                   evidence=f"损耗率 {r.rate:.1%}，平时约 {r.base:.1%}") for r in hit.itertuples()]


def rule_margin(monthly: pd.DataFrame, names: dict) -> list[dict]:
    """monthly: store_id, month, revenue, gross_profit, operating_profit（store_id='ALL' 表示全公司）。"""
    m = monthly.sort_values(["store_id", "month"]).copy()
    m["gm"] = m["gross_profit"] / m["revenue"]
    m["prev_gm"] = m.groupby("store_id")["gm"].shift(1)
    m["prev_rev"] = m.groupby("store_id")["revenue"].shift(1)
    m["prev_op"] = m.groupby("store_id")["operating_profit"].shift(1)
    out = []
    for r in m.dropna(subset=["prev_gm"]).itertuples():
        start, end = f"{r.month}-01", str(pd.Period(r.month, "M").end_time.date())
        drop = r.prev_gm - r.gm
        name = names.get(r.store_id, "全公司")
        if drop > 0.05:
            out.append(_alert(start=start, end=end, store_id=r.store_id, store=name, object="门店" if r.store_id != "ALL" else "全公司",
                              type="毛利率下降", metric="月毛利率", observed=r.gm, baseline=r.prev_gm, change=-drop,
                              unit="pct", severity="高" if drop > 0.08 else "中", rule="月毛利率比上月下降 > 5 个百分点",
                              evidence=f"毛利率 {r.gm:.1%}，上月 {r.prev_gm:.1%}，下降 {drop * 100:.1f} 个百分点"))
        if r.store_id == "ALL" and r.revenue > r.prev_rev and r.operating_profit < r.prev_op:
            out.append(_alert(start=start, end=end, store_id="ALL", store="全公司", object="全公司",
                              type="收入增长但利润下降", metric="月经营利润", observed=r.operating_profit,
                              baseline=r.prev_op, change=r.revenue / r.prev_rev - 1, unit="amount", severity="高",
                              rule="收入环比增长、经营利润环比下降",
                              evidence=f"收入环比 {r.revenue / r.prev_rev - 1:+.1%}，经营利润却下降"))
    return out


def rule_expense_ratio(exp: pd.DataFrame, names: dict, min_pp: float = 0.015) -> list[dict]:
    """exp: store_id, month, category, ratio（费用 / 收入）。
    双重差分：本店该费用占比相对前 3 个月平均的变化，减去其他门店同期变化的中位数。"""
    e = exp.sort_values(["store_id", "category", "month"]).copy()
    e["prev"] = e.groupby(["store_id", "category"])["ratio"].transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())
    e = e.dropna(subset=["prev"])
    e["chg"] = e["ratio"] - e["prev"]
    out = []
    for (month, cat), g in e.groupby(["month", "category"]):
        if len(g) < 3:
            continue
        for r in g.itertuples():
            others = g.loc[g["store_id"] != r.store_id, "chg"].median()
            did = r.chg - others
            if did > min_pp:
                out.append(_alert(start=f"{month}-01", end=str(pd.Period(month, "M").end_time.date()),
                                  store_id=r.store_id, store=names.get(r.store_id), object=cat, type="费用占比上升",
                                  metric=f"{cat}占收入比例", observed=r.ratio, baseline=r.prev, change=did, unit="pct",
                                  severity="高" if did > 2 * min_pp else "中",
                                  rule="占比变化比其他门店多 > 1.5 个百分点",
                                  evidence=f"{cat}占比 {r.ratio:.1%}（前 3 个月平均 {r.prev:.1%}），"
                                           f"比其他门店同期变化多 {did * 100:.1f} 个百分点"))
    return out


def model_multivariate(features: pd.DataFrame, names: dict, top: int = 15, seed: int = 42) -> list[dict]:
    """features: store_id, date + 若干数值特征（都是“相对本店平时”的比值或偏差）。"""
    f = features.dropna().reset_index(drop=True)
    cols = [c for c in f.columns if c not in ("store_id", "date")]
    if len(f) < 200 or not cols:
        return []
    X = f[cols].to_numpy()
    iso = IsolationForest(n_estimators=200, contamination=0.01, random_state=seed).fit(X)
    f["score"] = -iso.score_samples(X)
    f["flag"] = iso.predict(X) == -1
    z = (f[cols] - f[cols].mean()) / f[cols].std(ddof=0).replace(0, np.nan)
    out = []
    for i in f[f["flag"]].sort_values("score", ascending=False).head(top).index:
        main = z.loc[i].abs().idxmax()
        out.append(_alert(start=str(pd.Timestamp(f.at[i, "date"]).date()), end=str(pd.Timestamp(f.at[i, "date"]).date()),
                          store_id=f.at[i, "store_id"], store=names.get(f.at[i, "store_id"]), object="门店",
                          type="多指标异常", metric=main, observed=f.at[i, main], baseline=float(f[main].median()),
                          change=float(z.at[i, main]), unit="z", severity="低", rule="Isolation Forest（约 1% 被标记）",
                          evidence=f"偏离最大的指标是“{main}”（偏离平时 {z.at[i, main]:+.1f} 个标准差）"))
    return out


def _features_from_daily(daily: pd.DataFrame, extra: dict[str, str] | None = None) -> pd.DataFrame:
    """把门店日数据转换成“相对本店平时”的特征，供 Isolation Forest 使用。"""
    d = daily.copy()
    d["date"] = pd.to_datetime(d["date"])
    d = d.sort_values(["store_id", "date"])
    d["dow"] = d["date"].dt.day_of_week
    base = d.groupby(["store_id", "dow"])["y"].transform(lambda s: s.shift(1).rolling(4, min_periods=3).median())
    feats = pd.DataFrame({"store_id": d["store_id"], "date": d["date"], "销售额相对平时": d["y"] / base})
    for col, label in (extra or {}).items():
        feats[label] = d[col] - d.groupby("store_id")[col].transform("median")
    return feats.replace([np.inf, -np.inf], np.nan)


# ---------------------------------------------------------------------------
# 模拟数据
# ---------------------------------------------------------------------------
def detect_sim(db: Path = config.DB_PATH) -> pd.DataFrame:
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        q = lambda sql: pd.read_sql(sql, con)  # noqa: E731
        names = dict(con.execute("SELECT store_id, store_name_alias FROM stores").fetchall())
        daily = q("""SELECT store_id, date, SUM(net_revenue) AS y, SUM(net_revenue) - SUM(cogs) AS gp,
                            SUM(CASE WHEN promotion_flag = 1 THEN net_revenue ELSE 0 END) / SUM(net_revenue) AS promo
                     FROM sales GROUP BY store_id, date""")
        holidays = set(q("SELECT date FROM holidays WHERE holiday_flag = 1")["date"])
        cost = q("""SELECT p.product_id AS item, p.product_name AS item_name, substr(u.date,1,7) AS month,
                           u.quantity AS qty, u.purchase_cost AS cost_amount
                    FROM purchases u JOIN products p USING (product_id)""")
        waste = q("""SELECT i.store_id, i.date, i.waste_qty, i.opening_qty + i.received_qty + i.transfer_in_qty AS available_qty
                     FROM inventory_daily i JOIN products p USING (product_id)
                     WHERE p.shelf_life_days <= 4""")
        sm = q("SELECT store_id, month, net_revenue AS revenue, gross_profit, operating_profit FROM v_store_monthly")
        exp = q("""SELECT e.store_id, substr(e.date,1,7) AS month, e.category, SUM(e.amount) / s.rev AS ratio
                   FROM expenses e JOIN (SELECT store_id, substr(date,1,7) AS month, SUM(net_revenue) AS rev
                                         FROM sales GROUP BY store_id, month) s
                     ON s.store_id = e.store_id AND s.month = substr(e.date,1,7)
                   WHERE e.category IN ('人工', '房租', '水电', '营销')
                   GROUP BY e.store_id, month, e.category""")
    finally:
        con.close()
    company = sm.groupby("month", as_index=False)[["revenue", "gross_profit", "operating_profit"]].sum().assign(store_id="ALL")
    daily["gm"] = daily["gp"] / daily["y"]
    rows = (rule_weekly_sales(daily[["store_id", "date", "y"]], names, holidays)
            + rule_daily_drop(daily[["store_id", "date", "y"]], names)
            + rule_unit_cost(cost)
            + rule_waste_weekly(waste, names)
            + rule_margin(pd.concat([sm, company]), names)
            + rule_expense_ratio(exp, names)
            + model_multivariate(_features_from_daily(daily, {"gm": "毛利率偏差", "promo": "促销占比偏差"}), names))
    return _finish(rows)


# ---------------------------------------------------------------------------
# 真实数据 / 示例企业数据
# ---------------------------------------------------------------------------
def detect_real(db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    from src.real.reconcile import POSSIBLE_REASONS, build_reconciliation
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        q = lambda sql: pd.read_sql(sql, con)  # noqa: E731
        stores = q("SELECT store_id, alias, store_type FROM stores")
        names = dict(zip(stores["store_id"], stores["alias"]))
        direct = set(stores.loc[stores["store_type"] == "直营", "store_id"])
        daily = q("""SELECT store_id, business_date AS date, SUM(net_amount) AS y,
                            SUM(net_amount) / COUNT(DISTINCT ticket_key) AS avg_ticket,
                            SUM(CASE WHEN channel='外卖' THEN net_amount ELSE 0 END) / SUM(net_amount) AS takeaway
                     FROM pos_sales GROUP BY store_id, business_date""")
        cost = q("""SELECT item_code AS item, item_name, sales_unit AS unit, substr(doc_date,1,7) AS month, qty, cost_amount
                    FROM wholesale_sales WHERE cost_amount IS NOT NULL AND qty > 0""")
        pnl = q("SELECT store_id, month, revenue, gross_profit, operating_profit FROM v_direct_pnl_month WHERE revenue > 0")
        lines = q("""SELECT l.store_id, l.month, l.line_item AS category, l.amount / v.revenue AS ratio
                     FROM store_pnl_monthly l JOIN v_direct_pnl_month v USING (store_id, month)
                     WHERE l.section = '销售费用' AND l.line_item <> '小计' AND v.revenue > 0""")
        inv = q("SELECT * FROM store_inventory_monthly WHERE kind = '商品'")
    finally:
        con.close()
    rows = rule_weekly_sales(daily[["store_id", "date", "y"]], names)
    rows += rule_daily_drop(daily[["store_id", "date", "y"]], names, stores=direct)
    rows += rule_unit_cost(cost)
    company = pnl.groupby("month", as_index=False)[["revenue", "gross_profit", "operating_profit"]].sum().assign(store_id="ALL")
    rows += rule_margin(pd.concat([pnl, company]), names)
    rows += rule_expense_ratio(lines, names)

    # 损耗（月度）：赠品 + 试吃 + 报损 占出库成本的比例，与上月比较
    inv = inv.sort_values(["store_id", "month"]).copy()
    inv["rate"] = inv[["gift_amount", "tasting_amount", "waste_amount"]].fillna(0).sum(axis=1) / inv["outbound_cost"]
    inv["prev"] = inv.groupby("store_id")["rate"].shift(1)
    for r in inv.dropna(subset=["prev"]).itertuples():
        if r.prev > 0 and r.rate > 1.5 * r.prev and r.rate - r.prev > 0.01:
            rows.append(_alert(start=f"{r.month}-01", end=str(pd.Period(r.month, "M").end_time.date()), store_id=r.store_id,
                               store=names.get(r.store_id), object="门店（商品）", type="损耗率过高",
                               metric="（赠品+试吃+报损）/ 出库成本", observed=r.rate, baseline=r.prev,
                               change=r.rate / r.prev - 1, unit="pct", severity="中", rule="比上月高 50% 且多 1 个百分点",
                               evidence=f"比例 {r.rate:.1%}，上月 {r.prev:.1%}"))

    rec = build_reconciliation(db)
    for r in rec["revenue"].itertuples():
        if r.status_pnl == "需核查":
            rows.append(_alert(start=f"{r.month}-01", end=str(pd.Period(r.month, "M").end_time.date()), store_id=r.store_id,
                               store=r.alias, object="门店", type="对账差异", metric="经营报表收入 vs 收银实收",
                               observed=r.revenue, baseline=r.net_amount, change=r.pct_pnl, unit="amount",
                               severity="中", rule="差额率 > 3%", evidence=f"经营报表收入比收银实收 {r.pct_pnl:+.1%}",
                               to_check=POSSIBLE_REASONS))
    for r in rec["inventory"][rec["inventory"]["status"] == "不平衡"].itertuples():
        rows.append(_alert(start=f"{r.month}-01", end=str(pd.Period(r.month, "M").end_time.date()), store_id=r.store_id,
                           store=r.alias, object=f"库存（{r.kind}）", type="库存不平衡", metric="期末盘点 − 公式推算",
                           observed=r.count_amount, baseline=r.calc_closing, change=r.diff / r.calc_closing if r.calc_closing else np.nan,
                           unit="amount", severity="低", rule="库存恒等式差额 > 1 元",
                           evidence=f"期末盘点比公式推算多 {r.diff:,.0f}", to_check="核查手工调整、日杂入库是否漏登记"))

    feats = _features_from_daily(daily, {"avg_ticket": "客单价偏差", "takeaway": "外卖占比偏差"})
    rows += model_multivariate(feats, names)
    return _finish(rows)


def mask_alerts(al: pd.DataFrame, hide: bool) -> pd.DataFrame:
    """隐藏金额时：去掉金额类预警的当期值/基准值；证据里含金额的（库存差额）改成不含金额的说法。"""
    al = al.copy()
    if hide and len(al):
        money = al["unit"] == "amount"
        al.loc[money, ["observed", "baseline"]] = np.nan
        al.loc[al["type"] == "库存不平衡", "evidence"] = "期末盘点与公式推算不一致（金额已隐藏）"
        cost = al["type"] == "成本上涨"
        al.loc[cost, ["observed", "baseline"]] = np.nan
        al.loc[cost, "evidence"] = [f"{o} 月均单价比上月上涨 {c:.0%}（单价已隐藏）" + ("，涨幅异常大，请先核对数据" if c > 1 else "")
                                    for o, c in zip(al.loc[cost, "object"], al.loc[cost, "change"])]
    return al


# ---------------------------------------------------------------------------
# 用模拟数据里人工注入的异常检验识别能力
# ---------------------------------------------------------------------------
TYPE_MATCH = {"成本异常上涨": {"成本上涨"}, "损耗率过高": {"损耗率过高"}, "销量骤降": {"销量下降", "单日骤降"},
              "收入增长但利润下降": {"收入增长但利润下降", "毛利率下降"}, "费用占比变动": {"费用占比上升"}}


def evaluate(alerts: pd.DataFrame, injected: pd.DataFrame, product_names: dict) -> pd.DataFrame:
    """对每个注入的异常：有没有类型对得上、门店/商品对得上、时间有重叠的预警？"""
    rows = []
    for a in injected.itertuples():
        cand = alerts[alerts["type"].isin(TYPE_MATCH.get(a.type, set()))]
        cand = cand[(cand["start"] <= a.end) & (cand["end"] >= a.start)]
        if a.store_id not in ("ALL",):
            cand = cand[cand["store_id"] == a.store_id]
        if a.product_id in product_names:
            cand = cand[cand["object"] == product_names[a.product_id]]
        rows.append((a.anomaly_id, a.type, a.description, len(cand) > 0, len(cand),
                     cand["start"].min() if len(cand) else None))
    return pd.DataFrame(rows, columns=["编号", "注入的异常", "说明", "是否识别", "相关预警数", "最早预警期间"])
