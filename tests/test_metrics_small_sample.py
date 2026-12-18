"""小样本手工核算：先用纸笔算出答案，再断言 SQL / Python 结果一致。

手算：
    S01 收入 = 200 + 100 - 50 = 250；成本 = 120 + 60 - 30 = 150；毛利 100；费用 150；经营利润 -50
    S02 收入 = 240；成本 180；毛利 60；费用 20；经营利润 40
    S03 收入 0；费用 30；经营利润 -30；毛利率无法计算（应为空值，而不是 0 或报错）
    公司 收入 490；成本 330；毛利 160；费用 200；经营利润 -40；毛利率 160/490
"""
import sqlite3

import pandas as pd
import pytest

from src import metrics

PERIOD = ("2026-01-01", "2026-01-31")


def test_store_performance_matches_hand_calculation(mini_db):
    df = metrics.get_store_performance(*PERIOD, db_path=mini_db).set_index("store_id")
    assert df.loc["S01", "net_revenue"] == pytest.approx(250)
    assert df.loc["S01", "cogs"] == pytest.approx(150)
    assert df.loc["S01", "opex"] == pytest.approx(150)
    assert df.loc["S01", "operating_profit"] == pytest.approx(-50)
    assert df.loc["S02", "operating_profit"] == pytest.approx(40)
    assert df.loc["S03", "operating_profit"] == pytest.approx(-30)
    assert pd.isna(df.loc["S03", "gross_margin"])          # 收入为 0 → 比率为空


def test_company_kpis_match_hand_calculation(mini_db):
    k = metrics.get_company_kpis(*PERIOD, db_path=mini_db)
    assert k["net_revenue"] == pytest.approx(490)
    assert k["cogs"] == pytest.approx(330)
    assert k["opex"] == pytest.approx(200)
    assert k["operating_profit"] == pytest.approx(-40)
    assert k["gross_margin"] == pytest.approx(160 / 490)
    assert k["data_source"] == "TEST"


def test_monthly_view_matches_hand_calculation(mini_db):
    con = sqlite3.connect(mini_db)
    v = pd.read_sql("SELECT * FROM v_store_monthly", con).set_index("store_id")
    con.close()
    assert v.loc["S01", "net_revenue"] == pytest.approx(250)
    assert v.loc["S01", "operating_profit"] == pytest.approx(-50)
    assert v.loc["S03", "operating_profit"] == pytest.approx(-30)   # 只有费用的门店也不能丢
    assert pd.isna(v.loc["S03", "operating_margin"])


def test_naive_join_double_counts(mini_db):
    """反面教材：直接 JOIN 两张多行事实表，S01 收入会被放大（3 行销售 × 2 行费用）。"""
    con = sqlite3.connect(mini_db)
    naive = con.execute("""
        SELECT SUM(s.net_revenue) FROM sales s
        JOIN expenses e ON e.store_id = s.store_id WHERE s.store_id = 'S01'
    """).fetchone()[0]
    con.close()
    assert naive == pytest.approx(500)      # 错误结果：250 × 2
    correct = metrics.get_store_performance(*PERIOD, "S01", db_path=mini_db)["net_revenue"].iloc[0]
    assert correct == pytest.approx(250)


def test_empty_period_returns_note_not_zero(mini_db):
    k = metrics.get_company_kpis("2025-01-01", "2025-01-31", db_path=mini_db)
    assert k["net_revenue"] is None and k["note"] == "该期间没有销售数据"


def test_safe_change_handles_zero_and_negative():
    assert metrics.safe_change(110, 100)["pct"] == pytest.approx(0.10)
    assert metrics.safe_change(50, 0)["pct"] is None
    assert metrics.safe_change(50, -20)["pct"] is None
    assert "负数" in metrics.safe_change(50, -20)["note"]
    assert metrics.safe_change(None, 10)["change"] is None
