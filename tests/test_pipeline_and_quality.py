"""完整模拟数据集上的测试：可复现性、清洗、数据质量、无重复计数、注入异常、安全性。"""
import sqlite3

import pandas as pd
import pytest

import config
from src import generate_data, metrics


# ---------------- 可复现性 ----------------
def test_same_seed_same_data():
    a = generate_data.generate(seed=7, end="2025-08-31")
    b = generate_data.generate(seed=7, end="2025-08-31")
    for name in a:
        pd.testing.assert_frame_equal(a[name], b[name])


def test_different_seed_different_data():
    a = generate_data.generate(seed=7, end="2025-07-31")["sales"]
    b = generate_data.generate(seed=8, end="2025-07-31")["sales"]
    assert not a["quantity"].equals(b["quantity"])


# ---------------- 清洗与质量 ----------------
def test_quality_report_all_passed(full_db):
    failed = [c for c in full_db["report"].checks if c[2] != "通过"]
    assert not failed, failed


def test_cleaning_fixed_injected_issues(full_db):
    fixes = {(t, a): n for t, a, n in full_db["report"].fixes}
    assert fixes[("sales", "删除完全重复行")] == 25
    assert fixes[("expenses", "必填字段缺失 → 隔离（未用 0 填充）")] == 3
    q = pd.read_csv(full_db["base"] / "outputs" / "quarantine" / "expenses_quarantine.csv")
    assert len(q) == 3 and q["amount"].isna().all()      # 隔离而不是填 0


def test_database_constraints(full_db):
    con = sqlite3.connect(full_db["db"])
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    assert con.execute("SELECT COUNT(*) FROM products WHERE unit <> 'kg'").fetchone()[0] == 0
    assert con.execute("SELECT value FROM metadata WHERE key='data_source'").fetchone()[0] == "SIMULATED"
    con.close()


def test_inventory_identity_in_database(full_db):
    con = sqlite3.connect(full_db["db"])
    bad = con.execute("""
        SELECT COUNT(*) FROM inventory_daily
        WHERE ABS(opening_qty + received_qty - sold_qty + transfer_in_qty - transfer_out_qty
                  - waste_qty + other_adjustment - closing_qty) > 0.011
    """).fetchone()[0]
    con.close()
    assert bad == 0


# ---------------- 无重复计数 ----------------
def test_views_do_not_double_count(full_db):
    con = sqlite3.connect(full_db["db"])
    raw_rev = con.execute("SELECT SUM(net_revenue) FROM sales").fetchone()[0]
    raw_exp = con.execute("SELECT SUM(amount) FROM expenses").fetchone()[0]
    v_rev, v_exp, n = con.execute(
        "SELECT SUM(net_revenue), SUM(opex), COUNT(*) FROM v_store_monthly").fetchone()
    c_rev = con.execute("SELECT SUM(net_revenue) FROM v_company_monthly").fetchone()[0]
    p_rev = con.execute("SELECT SUM(net_revenue) FROM v_product_monthly").fetchone()[0]
    con.close()
    assert v_rev == pytest.approx(raw_rev)
    assert c_rev == pytest.approx(raw_rev)
    assert p_rev == pytest.approx(raw_rev)
    assert v_exp == pytest.approx(raw_exp)
    assert n == 5 * 12                                    # 5 家店 × 12 个月


def test_python_metrics_agree_with_sql_views(full_db):
    k = metrics.get_company_kpis("2026-03-01", "2026-03-31", db_path=full_db["db"])
    con = sqlite3.connect(full_db["db"])
    v = pd.read_sql("SELECT * FROM v_company_monthly WHERE month='2026-03'", con).iloc[0]
    con.close()
    assert k["net_revenue"] == pytest.approx(v["net_revenue"])
    assert k["operating_profit"] == pytest.approx(v["operating_profit"])


# ---------------- 注入异常能在数据中被看到 ----------------
def _q(db, sql, params=()):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql, params).fetchone()[0]
    finally:
        con.close()


def test_anomaly_A1_cost_spike(full_db):
    db = full_db["db"]
    sql = "SELECT SUM(purchase_cost)/SUM(quantity) FROM purchases WHERE product_id='P02' AND date BETWEEN ? AND ?"
    before = _q(db, sql, ("2026-01-01", "2026-02-28"))
    after = _q(db, sql, ("2026-03-01", "2026-04-30"))
    assert after / before > 1.15


def test_anomaly_A2_waste_spike(full_db):
    db = full_db["db"]
    w = lambda s, e: metrics.get_inventory_waste(s, e, "S03", db_path=db)  # noqa: E731
    fresh = ["P01", "P02", "P03", "P06"]
    during = w("2026-01-10", "2026-01-23").set_index("product_id").loc[fresh]
    normal = w("2025-12-01", "2025-12-31").set_index("product_id").loc[fresh]
    assert (during["waste_qty"].sum() / during["available_qty"].sum()) > \
        2 * (normal["waste_qty"].sum() / normal["available_qty"].sum())


def test_anomaly_A3_sales_drop(full_db):
    db = full_db["db"]
    sql = "SELECT SUM(quantity) FROM sales WHERE store_id='S02' AND date BETWEEN ? AND ?"
    week = _q(db, sql, ("2026-04-13", "2026-04-19"))
    prior_4w = _q(db, sql, ("2026-03-16", "2026-04-12")) / 4
    assert week < 0.75 * prior_4w


def test_anomaly_A4_revenue_up_profit_down(full_db):
    cmp = metrics.compare_periods("2026-05-01", "2026-05-31", "2026-04-01", "2026-04-30",
                                  db_path=full_db["db"]).set_index("metric")
    assert cmp.loc["net_revenue", "change"] > 0
    assert cmp.loc["operating_profit", "change"] < 0
    assert cmp.loc["gross_margin", "change"] < -0.05


def test_anomaly_A5_and_loss_making_store(full_db):
    """人工 = 固定部分 + 营业额提成，淡季提成下降会掩盖固定人工上涨。
    用双重差分思路：门店E 的人工增长 相对于 其他门店同期的人工增长，剔除共同的季节因素。"""
    db = full_db["db"]
    before = metrics.get_store_performance("2026-01-01", "2026-04-30", db_path=db).set_index("store_id")["labor"] / 4
    after = metrics.get_store_performance("2026-05-01", "2026-06-30", db_path=db).set_index("store_id")["labor"] / 2
    growth = after / before
    did = growth["S05"] / growth.drop("S05").mean()
    assert did > 1.15
    year = metrics.get_store_performance(config.START_DATE, config.END_DATE, db_path=db).set_index("store_id")
    assert year.loc["S04", "operating_profit"] < 0
    assert (year.drop("S04")["operating_profit"] > 0).all()


# ---------------- 安全：只读、参数校验 ----------------
def test_readonly_connection_blocks_writes(full_db):
    with metrics.connect_readonly(full_db["db"]) as con:
        with pytest.raises(sqlite3.OperationalError):
            con.execute("DELETE FROM sales")


@pytest.mark.parametrize("store_id", ["S01' OR '1'='1", "s01", "S1", "DROP TABLE sales"])
def test_invalid_store_id_rejected(full_db, store_id):
    with pytest.raises(ValueError):
        metrics.get_store_performance("2026-01-01", "2026-01-31", store_id, db_path=full_db["db"])


@pytest.mark.parametrize("start,end", [("2026/01/01", "2026-01-31"), ("2026-02-01", "2026-01-01"), ("abc", "2026-01-01")])
def test_invalid_dates_rejected(full_db, start, end):
    with pytest.raises(ValueError):
        metrics.get_company_kpis(start, end, db_path=full_db["db"])


def test_no_deprecated_pandas_attributes():
    """pandas 3.1 起 Timestamp.dayofweek 等旧写法会产生大量警告；防止再次写进代码。"""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    bad = re.compile(r"\.(dayofweek|dayofyear|weekofyear|daysinmonth)\b")
    hits = [f"{p.relative_to(root)}:{i}" for p in list((root / "src").rglob("*.py")) + list((root / "pages").glob("*.py"))
            + list((root / "tests").glob("*.py")) if p.name != "test_pipeline_and_quality.py"
            for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if bad.search(line)]
    assert not hits, f"请改用 day_of_week / day_of_year：{hits}"
