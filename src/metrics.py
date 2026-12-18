"""经营指标查询接口（看板和 AI Agent 都通过这里读数据）。

安全设计：
- 只读连接（SQLite URI mode=ro），任何写操作都会失败；
- 全部使用参数化 SQL（? 占位符），用户输入不会被拼进 SQL 语句；
- 先校验日期、门店/商品 ID，再查询；
- 每个结果都带上数据来源（模拟/真实）和查询区间。

口径（说明书第 5 节）：
    毛利润 = 净销售收入 - 销售成本
    经营利润（系统分析口径）= 毛利润 - 经营费用（房租、人工、水电、营销、库存报损）
    以上为管理分析口径，不替代正式审计会计报表。
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator

import pandas as pd

import config

_ID_RE = re.compile(r"^[A-Z]\d{2}$")


# ---------------------------------------------------------------------------
# 连接与校验
# ---------------------------------------------------------------------------
@contextmanager
def connect_readonly(db_path: Path | str = config.DB_PATH) -> Iterator[sqlite3.Connection]:
    path = Path(db_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"数据库不存在：{path}。请先运行 python -m src.pipeline")
    con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    try:
        yield con
    finally:
        con.close()


def _check_dates(start: str, end: str) -> None:
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"日期必须是 YYYY-MM-DD 格式：{start!r}, {end!r}") from exc
    if s > e:
        raise ValueError(f"开始日期 {start} 晚于结束日期 {end}")


def _check_id(value: str | None, kind: str) -> None:
    if value is not None and not _ID_RE.match(str(value)):
        raise ValueError(f"{kind} 格式不正确：{value!r}（应形如 S01 / P01）")


def get_data_source(db_path: Path | str = config.DB_PATH) -> str:
    with connect_readonly(db_path) as con:
        row = con.execute("SELECT value FROM metadata WHERE key = 'data_source'").fetchone()
    return row[0] if row else "UNKNOWN"


def safe_change(current: float | None, previous: float | None) -> dict:
    """计算变化率，并在上期为 0、负数或缺失时给出说明，避免误导性的百分比。"""
    if current is None or previous is None or pd.isna(current) or pd.isna(previous):
        return {"change": None, "pct": None, "note": "缺少对比期数据"}
    change = current - previous
    if previous == 0:
        return {"change": change, "pct": None, "note": "上期为 0，不计算百分比"}
    if previous < 0:
        return {"change": change, "pct": None, "note": "上期为负数，百分比无意义，仅报告绝对变化"}
    return {"change": change, "pct": change / previous, "note": ""}


# ---------------------------------------------------------------------------
# 核心查询（先聚合、后 JOIN）
# ---------------------------------------------------------------------------
_STORE_PERIOD_SQL = """
WITH s AS (
    SELECT store_id, SUM(net_revenue) AS net_revenue, SUM(cogs) AS cogs
    FROM sales WHERE date BETWEEN ? AND ? GROUP BY store_id
),
e AS (
    SELECT store_id, SUM(amount) AS opex,
           SUM(CASE WHEN category = '人工' THEN amount ELSE 0 END) AS labor,
           SUM(CASE WHEN category = '房租' THEN amount ELSE 0 END) AS rent,
           SUM(CASE WHEN category = '库存报损' THEN amount ELSE 0 END) AS waste_cost
    FROM expenses WHERE date BETWEEN ? AND ? GROUP BY store_id
)
SELECT st.store_id, st.store_name_alias,
       -- 期间内没有销售记录 = 该期间销售为 0（门店仍在经营，费用照常发生），
       -- 因此利润计算用 COALESCE 补 0；但利润率在收入为 0 时返回空值，不伪造比率。
       CASE WHEN s.store_id IS NULL THEN 0 ELSE 1 END AS has_sales,
       COALESCE(s.net_revenue, 0) AS net_revenue, COALESCE(s.cogs, 0) AS cogs,
       COALESCE(s.net_revenue, 0) - COALESCE(s.cogs, 0) AS gross_profit,
       COALESCE(e.opex, 0) AS opex, COALESCE(e.labor, 0) AS labor,
       COALESCE(e.rent, 0) AS rent, COALESCE(e.waste_cost, 0) AS waste_cost,
       COALESCE(s.net_revenue, 0) - COALESCE(s.cogs, 0) - COALESCE(e.opex, 0) AS operating_profit
FROM stores st
LEFT JOIN s ON s.store_id = st.store_id
LEFT JOIN e ON e.store_id = st.store_id
WHERE (? IS NULL OR st.store_id = ?)
ORDER BY st.store_id
"""


def _add_ratios(df: pd.DataFrame) -> pd.DataFrame:
    rev = df["net_revenue"].where(df["net_revenue"] != 0)  # 收入为 0 → 比率为空，而不是 0 或报错
    df["gross_margin"] = df["gross_profit"] / rev
    if "operating_profit" in df:
        df["operating_margin"] = df["operating_profit"] / rev
    if "labor" in df:
        df["labor_ratio"] = df["labor"] / rev
        df["rent_ratio"] = df["rent"] / rev
    return df


def get_store_performance(start_date: str, end_date: str, store_id: str | None = None,
                          db_path: Path | str = config.DB_PATH) -> pd.DataFrame:
    """门店在指定期间的收入、毛利、经营费用、经营利润及比率。"""
    _check_dates(start_date, end_date)
    _check_id(store_id, "store_id")
    with connect_readonly(db_path) as con:
        df = pd.read_sql_query(_STORE_PERIOD_SQL, con, params=[
            start_date, end_date, start_date, end_date, store_id, store_id])
    return _add_ratios(df)


def get_company_kpis(start_date: str, end_date: str,
                     db_path: Path | str = config.DB_PATH) -> dict:
    """公司整体 KPI。由门店结果汇总（每家店一行，不会重复）。"""
    df = get_store_performance(start_date, end_date, db_path=db_path)
    cols = ["net_revenue", "cogs", "gross_profit", "opex", "operating_profit"]
    has_data = bool(df["has_sales"].any())
    totals = {c: (float(df[c].sum()) if has_data else None) for c in cols}
    rev = totals["net_revenue"]
    totals["gross_margin"] = totals["gross_profit"] / rev if rev else None
    totals["operating_margin"] = totals["operating_profit"] / rev if rev else None
    totals.update(period=f"{start_date}~{end_date}", currency=config.CURRENCY,
                  data_source=get_data_source(db_path),
                  note="" if has_data else "该期间没有销售数据")
    return totals


def compare_periods(start_date: str, end_date: str, compare_start: str, compare_end: str,
                    db_path: Path | str = config.DB_PATH) -> pd.DataFrame:
    """两个期间的 KPI 对比（本期 vs 对比期）。"""
    cur = get_company_kpis(start_date, end_date, db_path)
    prev = get_company_kpis(compare_start, compare_end, db_path)
    rows = []
    for k in ["net_revenue", "cogs", "gross_profit", "gross_margin", "opex", "operating_profit",
              "operating_margin"]:
        if k.endswith("margin"):  # 比率类：报告百分点差，不算“变化率的变化率”
            ch = None if cur[k] is None or prev[k] is None else cur[k] - prev[k]
            rows.append((k, cur[k], prev[k], ch, None, "百分点变化"))
        else:
            c = safe_change(cur[k], prev[k])
            rows.append((k, cur[k], prev[k], c["change"], c["pct"], c["note"]))
    return pd.DataFrame(rows, columns=["metric", "current", "previous", "change", "pct_change", "note"])


def get_product_performance(start_date: str, end_date: str, product_id: str | None = None,
                            db_path: Path | str = config.DB_PATH) -> pd.DataFrame:
    """SKU 销量、净销售额、毛利（经营费用不分摊到 SKU）。"""
    _check_dates(start_date, end_date)
    _check_id(product_id, "product_id")
    sql = """
    SELECT p.product_id, p.product_name, p.category, p.unit,
           SUM(s.quantity) AS net_quantity, SUM(s.net_revenue) AS net_revenue,
           SUM(s.cogs) AS cogs, SUM(s.net_revenue) - SUM(s.cogs) AS gross_profit
    FROM products p
    JOIN sales s ON s.product_id = p.product_id AND s.date BETWEEN ? AND ?
    WHERE (? IS NULL OR p.product_id = ?)
    GROUP BY p.product_id ORDER BY gross_profit DESC
    """
    with connect_readonly(db_path) as con:
        df = pd.read_sql_query(sql, con, params=[start_date, end_date, product_id, product_id])
    return _add_ratios(df)


def get_inventory_waste(start_date: str, end_date: str, store_id: str | None = None,
                        db_path: Path | str = config.DB_PATH) -> pd.DataFrame:
    """门店×SKU 损耗率 = 报损量 / (期初 + 入库 + 调入)。同一单位 kg 内计算。"""
    _check_dates(start_date, end_date)
    _check_id(store_id, "store_id")
    sql = """
    WITH d AS (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY store_id, product_id ORDER BY date) AS rn
        FROM inventory_daily WHERE date BETWEEN ? AND ? AND (? IS NULL OR store_id = ?)
    )
    SELECT d.store_id, d.product_id, p.product_name, p.unit,
           SUM(CASE WHEN rn = 1 THEN opening_qty ELSE 0 END)
             + SUM(received_qty) + SUM(transfer_in_qty)       AS available_qty,
           SUM(sold_qty) AS sold_qty, SUM(waste_qty) AS waste_qty
    FROM d JOIN products p ON p.product_id = d.product_id
    GROUP BY d.store_id, d.product_id ORDER BY d.store_id, d.product_id
    """
    with connect_readonly(db_path) as con:
        df = pd.read_sql_query(sql, con, params=[start_date, end_date, store_id, store_id])
    df["waste_rate"] = df["waste_qty"] / df["available_qty"].where(df["available_qty"] > 0)
    return df


if __name__ == "__main__":
    pd.set_option("display.width", 160)
    print("数据来源：", get_data_source())
    k = get_company_kpis("2026-05-01", "2026-05-31")
    print("2026-05 公司 KPI：", {key: (round(v, 3) if isinstance(v, float) else v) for key, v in k.items()})
    print(compare_periods("2026-05-01", "2026-05-31", "2026-04-01", "2026-04-30").round(3))
