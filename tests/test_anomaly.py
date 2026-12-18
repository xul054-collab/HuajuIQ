"""异常检测：规则是否按预期触发、能否找回模拟数据里注入的异常。"""
import numpy as np
import pandas as pd
import pytest

from src import anomaly as A


def _daily(stores=("S1", "S2"), days=70, drop=None, seed=0):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2026-01-05", periods=days, freq="D")          # 从周一开始
    rows = []
    for s in stores:
        for d in dates:
            y = 1000 * (1.2 if d.day_of_week >= 5 else 1.0) * rng.lognormal(0, 0.05)
            if drop and s == drop[0] and drop[1] <= d <= drop[2]:
                y *= 0.5
            rows.append((s, d.strftime("%Y-%m-%d"), y))
    return pd.DataFrame(rows, columns=["store_id", "date", "y"])


def test_weekly_drop_found_only_where_injected():
    daily = _daily(drop=("S2", pd.Timestamp("2026-02-23"), pd.Timestamp("2026-03-01")))
    al = pd.DataFrame(A.rule_weekly_sales(daily, {"S1": "店1", "S2": "店2"}))
    drops = al[al["type"] == "销量下降"]
    assert set(drops["store_id"]) == {"S2"} and set(drops["start"]) == {"2026-02-23"}
    assert drops["severity"].iloc[0] == "高"                         # 只有平时的 50%


def test_unit_cost_compares_within_same_unit():
    """同一商品按“件”和按“KG”出库，单价差十几倍；混在一起会误报，分开就不会。"""
    rows = []
    for month, mix in (("2026-06", 0.9), ("2026-07", 0.1)):           # 7 月“件”的比例大幅变化
        rows += [("A1", "某商品", "KG", month, 100 * mix, 100 * mix * 70),
                 ("A1", "某商品", "件", month, 100 * (1 - mix), 100 * (1 - mix) * 1000)]
    cost = pd.DataFrame(rows, columns=["item", "item_name", "unit", "month", "qty", "cost_amount"])
    assert A.rule_unit_cost(cost) == []                              # 单价其实没变
    cost.loc[(cost["unit"] == "KG") & (cost["month"] == "2026-07"), "cost_amount"] *= 1.25
    hits = A.rule_unit_cost(cost)
    assert len(hits) == 1 and "按KG" in hits[0]["object"] and hits[0]["severity"] == "高"


def test_expense_ratio_uses_difference_in_differences():
    """所有门店的人工占比一起上升（季节性），不报警；只有一家多涨，才报警。"""
    rows = []
    for m, base in (("2026-01", 0.10), ("2026-02", 0.10), ("2026-03", 0.10), ("2026-04", 0.13)):
        for s in ("S1", "S2", "S3", "S4"):
            rows.append((s, m, "人工", base + (0.03 if (s == "S4" and m == "2026-04") else 0)))
    al = A.rule_expense_ratio(pd.DataFrame(rows, columns=["store_id", "month", "category", "ratio"]), {})
    assert [a["store_id"] for a in al] == ["S4"]


def test_margin_and_revenue_up_profit_down():
    m = pd.DataFrame({"store_id": "ALL", "month": ["2026-04", "2026-05"], "revenue": [100.0, 110.0],
                      "gross_profit": [40.0, 30.0], "operating_profit": [10.0, -2.0]})
    types = {a["type"] for a in A.rule_margin(m, {})}
    assert types == {"毛利率下降", "收入增长但利润下降"}


def test_all_injected_anomalies_are_found(full_db):
    import sqlite3
    al = A.detect_sim(full_db["db"])
    inj = pd.read_csv(full_db["base"] / "synthetic" / "injected_anomalies.csv", encoding="utf-8-sig")
    names = dict(sqlite3.connect(full_db["db"]).execute("SELECT product_id, product_name FROM products").fetchall())
    ev = A.evaluate(al, inj, names)
    assert ev["是否识别"].all(), ev
    assert set(al.columns) == set(A.COLUMNS) and al["to_check"].ne("").all()   # 每条都有待核查事项


def test_masked_alerts_hide_amounts():
    al = pd.DataFrame([dict(start="2026-06-01", end="2026-06-30", store_id="D1", store="直营店1", object="库存（日杂）",
                            type="库存不平衡", metric="", observed=2458.0, baseline=2158.0, change=0.1, unit="amount",
                            severity="低", rule="", evidence="期末盘点比公式推算多 300", to_check="")])
    out = A.mask_alerts(al, hide=True)
    assert out["observed"].isna().all() and "300" not in out["evidence"].iloc[0]
