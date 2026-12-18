"""看板的数据层：所有图表需要的数字都从这里取，页面文件里不写 SQL。

两种数据模式：
- 模拟数据：database/huajuiq.db（可公开展示）
- 真实数据（脱敏）：database/huajuiq_real.db（仅本地）。门店一律显示代号；
  打开“隐藏金额”后，所有金额换算成指数（首月直营门店收银总额 = 100），
  只保留相对大小和比率，外人看不出公司的真实营业额。

所有连接都是只读的。
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

import config

SIM = "模拟数据"
REAL = "真实数据（脱敏）"


def _read(db: Path, sql: str, params: tuple = ()) -> pd.DataFrame:
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        return pd.read_sql_query(sql, con, params=params)
    finally:
        con.close()


def available_modes(sim_db: Path = config.DB_PATH, real_db: Path = config.REAL_DB_PATH,
                    demo: bool | None = None) -> list[str]:
    """演示模式下，第二个数据源是虚构的示例企业数据（界面上显示为“示例企业数据（虚构）”）。"""
    modes = []
    if Path(sim_db).exists() and not config.UPLOAD_ONLY:        # 空白上传版不提供模拟数据
        modes.append(SIM)
    if Path(real_db).exists():
        modes.append(REAL)
    return modes


def mode_label(mode: str) -> str:
    """界面上显示的数据来源名称。"""
    if mode == REAL and config.UPLOAD_ONLY:
        return "我上传的数据"
    return "示例企业数据（虚构）" if (mode == REAL and config.DEMO_MODE) else mode


# ---------------------------------------------------------------------------
# 金额脱敏
# ---------------------------------------------------------------------------
@dataclass
class Masker:
    """enabled=True 时，把金额除以 base 再乘 100，变成指数。比率类字段（毛利率等）不受影响。"""
    enabled: bool = False
    base: float = 1.0
    label: str = ""

    def apply(self, df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
        if not self.enabled or not self.base:
            return df
        out = df.copy()
        for c in cols:
            if c in out:
                out[c] = out[c] / self.base * 100
        return out

    @property
    def unit(self) -> str:
        return "指数" if self.enabled else "元"


def real_masker(enabled: bool, db: Path = config.REAL_DB_PATH) -> Masker:
    if not enabled:
        return Masker(False)
    base = _read(db, """
        SELECT SUM(p.net_amount) FROM pos_sales p JOIN stores s USING (store_id)
        WHERE s.store_type = '直营'
          AND substr(p.business_date, 1, 7) = (SELECT MIN(substr(business_date, 1, 7)) FROM pos_sales)
    """).iloc[0, 0]
    return Masker(True, float(base or 1.0), "金额已指数化：首月直营门店收银总额 = 100")


# ---------------------------------------------------------------------------
# 模拟数据
# ---------------------------------------------------------------------------
def sim_company_monthly(db: Path = config.DB_PATH) -> pd.DataFrame:
    return _read(db, "SELECT * FROM v_company_monthly ORDER BY month")


def sim_store_monthly(db: Path = config.DB_PATH) -> pd.DataFrame:
    return _read(db, "SELECT * FROM v_store_monthly ORDER BY store_id, month")


def sim_product_monthly(db: Path = config.DB_PATH) -> pd.DataFrame:
    return _read(db, "SELECT * FROM v_product_monthly ORDER BY product_id, month")


def sim_daily_store(db: Path = config.DB_PATH) -> pd.DataFrame:
    return _read(db, """
        SELECT s.date, st.store_name_alias AS store, SUM(s.net_revenue) AS net_revenue,
               SUM(s.net_revenue) - SUM(s.cogs) AS gross_profit
        FROM sales s JOIN stores st USING (store_id)
        GROUP BY s.date, st.store_name_alias ORDER BY s.date
    """)


def sim_waste(db: Path = config.DB_PATH) -> pd.DataFrame:
    return _read(db, "SELECT * FROM v_inventory_waste_monthly")


# ---------------------------------------------------------------------------
# 真实数据（门店只返回代号，不返回真实店名）
# ---------------------------------------------------------------------------
def real_date_range(db: Path = config.REAL_DB_PATH) -> tuple[str, str]:
    r = _read(db, "SELECT MIN(business_date), MAX(business_date) FROM pos_sales").iloc[0]
    return r.iloc[0], r.iloc[1]


def real_direct_pnl(db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    """直营门店月度损益（经营报表口径）。只保留有收入的门店-月份。"""
    df = _read(db, """
        SELECT s.alias AS store, v.* FROM v_direct_pnl_month v JOIN stores s USING (store_id)
        WHERE v.revenue > 0 ORDER BY v.store_id, v.month
    """)
    df["gross_margin"] = df["gross_profit"] / df["revenue"]
    df["operating_margin"] = df["operating_profit"] / df["revenue"]
    return df


def real_pos_daily(db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    return _read(db, """
        SELECT p.business_date AS date, s.alias AS store, s.store_type,
               SUM(p.net_amount) AS net_amount, COUNT(DISTINCT p.ticket_key) AS tickets,
               SUM(CASE WHEN p.channel = '外卖' THEN p.net_amount ELSE 0 END) AS takeaway_amount
        FROM pos_sales p JOIN stores s USING (store_id)
        GROUP BY p.business_date, s.alias, s.store_type ORDER BY p.business_date
    """)


def real_category_mix(store_type: str = "直营", start: str = "0000", end: str = "9999",
                      db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    return _read(db, """
        SELECT p.category, p.channel, SUM(p.net_amount) AS net_amount, SUM(p.qty_kg) AS qty_kg,
               COUNT(*) AS lines
        FROM pos_sales p JOIN stores s USING (store_id)
        WHERE s.store_type = ? AND p.business_date BETWEEN ? AND ?
        GROUP BY p.category, p.channel ORDER BY net_amount DESC
    """, (store_type, start, end))


def real_top_products(store_type: str = "直营", start: str = "0000", end: str = "9999", n: int = 15,
                      db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    return _read(db, """
        SELECT p.product_name, p.category, SUM(p.net_amount) AS net_amount, SUM(p.qty_kg) AS qty_kg,
               COUNT(DISTINCT p.ticket_key) AS tickets
        FROM pos_sales p JOIN stores s USING (store_id)
        WHERE s.store_type = ? AND p.business_date BETWEEN ? AND ?
        GROUP BY p.product_name, p.category ORDER BY net_amount DESC LIMIT ?
    """, (store_type, start, end, n))


def real_wholesale_monthly(db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    return _read(db, "SELECT * FROM v_wholesale_month WHERE customer_type = '加盟' ORDER BY month")


def real_franchise_ranking(db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    """加盟店：收银终端销售额 vs 从总部进货额（同一家店两种视角）。"""
    return _read(db, """
        WITH pos AS (SELECT store_id, SUM(net_amount) AS pos_sales FROM pos_sales GROUP BY store_id),
             ws  AS (SELECT store_id, SUM(amount_incl_tax) AS purchases_from_hq,
                            SUM(cost_amount) AS hq_cost
                     FROM wholesale_sales WHERE customer_type = '加盟' GROUP BY store_id)
        SELECT s.alias AS store, pos.pos_sales, ws.purchases_from_hq, ws.hq_cost
        FROM stores s LEFT JOIN pos USING (store_id) LEFT JOIN ws USING (store_id)
        WHERE s.store_type = '加盟' AND (pos.pos_sales IS NOT NULL OR ws.purchases_from_hq IS NOT NULL)
        ORDER BY pos.pos_sales DESC
    """)


def real_reconciliation(db: Path = config.REAL_DB_PATH) -> dict[str, pd.DataFrame]:
    from src.real.reconcile import build_reconciliation
    return build_reconciliation(db)


def real_quality_report(path: Path = config.REAL_OUTPUT_DIR / "data_quality_report.md") -> str:
    return Path(path).read_text(encoding="utf-8") if Path(path).exists() else ""


def parse_md_report(text: str) -> dict[str, pd.DataFrame]:
    """把 Markdown 报告里的表格按“## 小标题”拆成 DataFrame，方便在看板里用表格和数字展示。"""
    sections, current, rows = {}, None, []

    def flush():
        if current and len(rows) >= 2:
            header = [c.strip() for c in rows[0].strip("|").split("|")]
            body = [[c.strip() for c in r.strip("|").split("|")] for r in rows[2:]]
            sections[current] = pd.DataFrame(body, columns=header)

    for line in text.splitlines():
        if line.startswith("## "):
            flush()
            current, rows = line[3:].strip(), []
        elif line.startswith("|"):
            rows.append(line.strip())
    flush()
    return sections


# ---------------------------------------------------------------------------
# 预测与分类所需的数据
# ---------------------------------------------------------------------------
def sim_product_lines(db: Path = config.DB_PATH) -> pd.DataFrame:
    return _read(db, """SELECT s.date, p.product_name AS product, s.net_revenue AS amount
                        FROM sales s JOIN products p USING (product_id)""")


def real_product_lines(store_type: str = "直营", db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    return _read(db, """SELECT p.business_date AS date, p.product_name AS product, p.net_amount AS amount
                        FROM pos_sales p JOIN stores s USING (store_id) WHERE s.store_type = ?""", (store_type,))


def real_store_features(min_days: int = 60, db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    """门店分群用的特征，全部按数据自动确定：
    日均销售额、客单价、外卖占比、团购占比，以及“销售额最大的品类”的占比（列名用该品类的真实名称）。
    在所有门店中都为 0 的特征（例如数据里没有团购）会自动去掉。只取营业天数足够的门店。"""
    top = _read(db, """SELECT category, SUM(net_amount) AS amt FROM pos_sales
                       WHERE category IS NOT NULL AND category <> '' GROUP BY category ORDER BY amt DESC LIMIT 1""")
    top_cat = top["category"].iloc[0] if len(top) else ""
    df = _read(db, """
        SELECT s.alias AS store,
               SUM(p.net_amount) * 1.0 / COUNT(DISTINCT p.business_date)                         AS 日均销售额,
               SUM(p.net_amount) / COUNT(DISTINCT p.ticket_key)                                   AS 客单价,
               SUM(CASE WHEN p.channel = '外卖' THEN p.net_amount ELSE 0 END) / SUM(p.net_amount) AS 外卖占比,
               SUM(CASE WHEN p.category = ? THEN p.net_amount ELSE 0 END) / SUM(p.net_amount)     AS top_share,
               SUM(CASE WHEN p.is_groupbuy = 1 THEN p.net_amount ELSE 0 END) / SUM(p.net_amount)   AS 团购占比,
               s.store_type AS 门店类型
        FROM pos_sales p JOIN stores s USING (store_id)
        GROUP BY s.alias, s.store_type HAVING COUNT(DISTINCT p.business_date) >= ?
    """, (top_cat, min_days))
    df = df.rename(columns={"top_share": f"{top_cat}占比"})
    constant = [c for c in df.columns if c not in ("store", "门店类型") and df[c].nunique() <= 1]
    return df.drop(columns=constant)


def insight_revenue_up_profit_down(monthly: pd.DataFrame, month_col: str = "month", revenue: str = "revenue",
                                   profit: str = "operating_profit", gross_profit: str | None = "gross_profit",
                                   show_amounts: bool = True) -> list[str]:
    """从数据里自动找出“收入比上月增长、经营利润却下降”的月份，返回说明文字（没有就返回空列表）。"""
    m = monthly.sort_values(month_col).reset_index(drop=True)
    out = []
    for i in range(1, len(m)):
        cur, prev = m.iloc[i], m.iloc[i - 1]
        if prev[revenue] > 0 and cur[revenue] > prev[revenue] and cur[profit] < prev[profit]:
            text = f"{cur[month_col]} 收入比上月增长 {(cur[revenue] / prev[revenue] - 1):.1%}，经营利润却" + (
                f"从 {prev[profit]:,.0f} 降到 {cur[profit]:,.0f}" if show_amounts else
                f"由{'盈' if prev[profit] >= 0 else '亏'}转{'亏' if cur[profit] < 0 else '盈'}" if (prev[profit] >= 0) != (cur[profit] >= 0)
                else "下降")
            if gross_profit and gross_profit in m:
                gm_c, gm_p = cur[gross_profit] / cur[revenue], prev[gross_profit] / prev[revenue]
                if gm_c < gm_p - 0.01:
                    text += f"；毛利率从 {gm_p:.1%} 降到 {gm_c:.1%}，主要原因是毛利率下降（例如打折促销或进价上涨）"
                else:
                    text += "；毛利率变化不大，主要原因可能是费用增加"
            out.append(text + "。")
    return out


def real_members(db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    return _read(db, "SELECT member_key, month, net_amount FROM member_sales")


def forecast_input(mode: str) -> pd.DataFrame:
    """预测用的门店日销售额：列 date, store, y。"""
    if mode == SIM:
        return sim_daily_store().rename(columns={"net_revenue": "y"})[["date", "store", "y"]]
    return real_pos_daily().rename(columns={"net_amount": "y"})[["date", "store", "y"]]


def capability_report(mode: str):
    from src.capabilities import assess
    return assess(config.DB_PATH, "sim") if mode == SIM else assess(config.REAL_DB_PATH, "real")


def run_forecast(mode: str):
    from src import forecast
    return forecast.run(forecast_input(mode))


def abc_table(mode: str, store_type: str = "直营") -> pd.DataFrame:
    from src.segmentation import ABC_ADVICE, abc_xyz
    lines = sim_product_lines() if mode == SIM else real_product_lines(store_type)
    out = abc_xyz(lines)
    out["建议"] = out["class"].map(ABC_ADVICE)
    return out


def store_clusters():
    from src.segmentation import cluster_stores, describe_clusters
    f = real_store_features()
    types = f.pop("门店类型")
    cl, info = cluster_stores(f)
    cl["门店类型"] = cl["store"].map(dict(zip(f["store"], types)))
    prof = describe_clusters(cl.drop(columns=["门店类型"])) if "k" in info else pd.DataFrame()
    return cl, prof, info


def member_segments() -> pd.DataFrame:
    from src.segmentation import member_rfm
    return member_rfm(real_members())


def real_store_history(db: Path = config.REAL_DB_PATH) -> pd.DataFrame:
    """每家直营门店的逐月指标（历史报告页的跨月对比）。"""
    pos = _read(db, """
        SELECT s.alias AS store, substr(p.business_date,1,7) AS month, SUM(p.net_amount) AS sales,
               SUM(p.net_amount) / COUNT(DISTINCT p.ticket_key) AS avg_ticket,
               SUM(CASE WHEN p.channel='外卖' THEN p.net_amount ELSE 0 END) / SUM(p.net_amount) AS takeaway_share
        FROM pos_sales p JOIN stores s USING (store_id) WHERE s.store_type = '直营'
        GROUP BY s.alias, month""")
    pnl = _read(db, """SELECT s.alias AS store, v.month, v.revenue, v.operating_profit
                       FROM v_direct_pnl_month v JOIN stores s USING (store_id) WHERE v.revenue > 0""")
    out = pos.merge(pnl, on=["store", "month"], how="outer").sort_values(["store", "month"])
    out["sales_mom"] = out.groupby("store")["sales"].pct_change(fill_method=None)
    out["operating_margin"] = out["operating_profit"] / out["revenue"]
    return out


def alerts(mode: str) -> pd.DataFrame:
    """经营异常预警（规则 + Isolation Forest）。"""
    from src import anomaly
    return anomaly.detect_sim() if mode == SIM else anomaly.detect_real()


def anomaly_evaluation() -> pd.DataFrame:
    """模拟数据：用人工注入的异常检验识别能力。"""
    from src import anomaly
    inj = config.SYNTHETIC_DIR / "injected_anomalies.csv"
    if not inj.exists():
        return pd.DataFrame()
    names = dict(zip(*_read(config.DB_PATH, "SELECT product_id, product_name FROM products").T.values))
    return anomaly.evaluate(anomaly.detect_sim(), pd.read_csv(inj, encoding="utf-8-sig"), names)


def redact_words(db: Path = config.REAL_DB_PATH) -> list[str]:
    """对外展示（隐藏金额）时需要隐藏的品牌词。只用于替换，从不显示。"""
    from src.real.stores import brand_words
    if not Path(db).exists():
        return []
    names = _read(db, "SELECT real_name FROM stores")["real_name"].tolist()
    return brand_words(names, Path(config.REAL_RAW_DIR) / "redact_words.txt")


def redact_obj(obj, words: list[str]):
    """把 DataFrame（或其中的列表、字典）里所有文字列的品牌词换成“品牌”。"""
    from src.real.stores import redact
    if not words:
        return obj
    if isinstance(obj, pd.DataFrame):
        out = obj.copy()
        for c in out.columns:
            if out[c].dtype == object or str(out[c].dtype) in ("string", "str"):
                out[c] = out[c].map(lambda v: redact(v, words))
        return out
    if isinstance(obj, (list, tuple)):
        return type(obj)(redact_obj(x, words) for x in obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v, words) for k, v in obj.items()}
    if isinstance(obj, str):
        return redact(obj, words)
    return obj


def warehouse_db(mode: str, hide: bool = False) -> Path:
    """当前数据的分析数据仓库（星型模型）。业务库更新后自动重建。真实数据隐藏金额时用脱敏版本。"""
    from src import warehouse
    if mode == SIM:
        src, out = Path(config.DB_PATH), config.OUTPUT_DIR / "warehouse" / "sim"
    else:
        src = Path(config.REAL_DB_PATH)
        out = Path(config.REAL_OUTPUT_DIR) / "warehouse" / ("masked" if hide else "full")
    db = out / "warehouse.db"
    if not db.exists() or db.stat().st_mtime < src.stat().st_mtime:
        warehouse.export("sim" if mode == SIM else "real", mask=hide if mode == REAL else False, out_dir=out, db=src)
    return db
