"""SQL 分析库：每个查询的结果都用另一种方法（pandas 或数学关系）核对，保证 SQL 写对了。"""
import sqlite3

import pandas as pd
import pytest

from src import sql_library as S
from src import warehouse as W
from tests.test_warehouse import real_db, sim_wh  # noqa: F401  （复用夹具）

Q = {q.file[:2]: q for q in S.load_queries()}


def run(no, db):
    return S.run(Q[no], db)


def table(db, name):
    con = sqlite3.connect(db)
    try:
        return pd.read_sql(f"SELECT * FROM {name}", con)
    finally:
        con.close()


@pytest.fixture(scope="module")
def real_wh(real_db, tmp_path_factory):  # noqa: F811
    out = tmp_path_factory.mktemp("wh_real")
    W.export("real", mask=False, out_dir=out, db=real_db)
    return out / "warehouse.db"


def test_every_query_is_documented():
    assert len(Q) >= 14
    for q in Q.values():
        assert q.question and q.techniques and q.reading, q.file


def test_monthly_kpi_matches_pandas(sim_wh):  # noqa: F811
    r = run("01", sim_wh["wh"]).set_index("month_key")
    f = table(sim_wh["wh"], "fact_store_month").groupby("month_key").sum(numeric_only=True)
    assert r["revenue"].to_numpy() == pytest.approx(f["revenue"].to_numpy())
    assert r["gross_margin"].to_numpy() == pytest.approx((f["gross_profit"] / f["revenue"]).to_numpy())
    mom = f["revenue"].pct_change()
    assert r["revenue_mom"].iloc[1:].to_numpy() == pytest.approx(mom.iloc[1:].to_numpy())


def test_store_ranking(sim_wh):  # noqa: F811
    r = run("02", sim_wh["wh"])
    f = table(sim_wh["wh"], "fact_store_month")
    last = f[f["month_key"] == f["month_key"].max()]
    best = last.loc[last["operating_profit"].idxmax(), "operating_profit"]
    assert r.iloc[0]["profit_rank"] == 1 and r.iloc[0]["operating_profit"] == pytest.approx(best)
    assert r["revenue_share"].sum() == pytest.approx(1)


def test_revenue_up_profit_down_rows_meet_condition(sim_wh):  # noqa: F811
    r = run("03", sim_wh["wh"])
    assert len(r) and (r["revenue_growth"] > 0).all() and (r["profit_change"] < 0).all()
    assert "2026-05" in set(r["month_key"])                     # 模拟数据 5 月注入的大促


def test_profit_bridge_adds_up(sim_wh):  # noqa: F811
    r = run("04", sim_wh["wh"])
    assert (r["check_total"] - r["profit_change"]).abs().max() < 0.01


def test_weekday_and_moving_average(sim_wh):  # noqa: F811
    w = run("05", sim_wh["wh"])
    assert list(w["weekday"]) == [1, 2, 3, 4, 5, 6, 7] and w["index_vs_average"].mean() == pytest.approx(1)
    ma = run("06", sim_wh["wh"])
    one = ma[ma["store_name"] == ma["store_name"].iloc[0]].reset_index(drop=True)
    assert one.loc[6, "ma7"] == pytest.approx(one.loc[0:6, "net_amount"].mean())
    assert one.loc[20, "ma7"] == pytest.approx(one.loc[14:20, "net_amount"].mean())
    assert one.loc[0, "days_in_window"] == 1 and one.loc[10, "days_in_window"] == 7


def test_pareto_abc(sim_wh):  # noqa: F811
    r = run("07", sim_wh["wh"])
    assert r["cum_share"].iloc[-1] == pytest.approx(1) and r["abc_class"].iloc[0] == "A"
    order = {"A": 0, "B": 1, "C": 2}
    assert r["abc_class"].map(order).is_monotonic_increasing
    from src.segmentation import abc_xyz                         # 和 Python 版 ABC 分类结果一致
    s = table(sim_wh["wh"], "fact_sales").merge(table(sim_wh["wh"], "dim_product"), on="product_key")
    py = abc_xyz(s.rename(columns={"product_name": "product", "net_amount": "amount", "date_key": "date"}))
    assert dict(zip(py["product"], py["ABC"])) == dict(zip(r["product_name"], r["abc_class"]))


def test_category_channel_mix(sim_wh):  # noqa: F811
    r = run("08", sim_wh["wh"])
    assert (r["store_sales"] + r["takeaway_sales"] - r["total_sales"]).abs().max() < 0.01
    total = table(sim_wh["wh"], "fact_sales")["net_amount"].sum()
    assert r["total_sales"].sum() == pytest.approx(total)


def test_expense_vs_peers_and_alerts_and_forecast(sim_wh):  # noqa: F811
    e = run("11", sim_wh["wh"])
    assert e.groupby("month_key")["labor_vs_peers"].sum().abs().max() < 1e-9      # 和同月平均的差加起来是 0
    a = run("12", sim_wh["wh"])
    assert a["alerts"].sum() == len(table(sim_wh["wh"], "fact_alert"))
    f = run("13", sim_wh["wh"])
    assert len(f) == table(sim_wh["wh"], "fact_forecast")["store_key"].nunique()


def test_member_cohort_and_rfm(real_wh):
    c = run("09", real_wh)
    first = c[c["months_since_first"] == 0]
    assert (first["retention_rate"] == 1).all()                 # 第 0 个月一定是 100%
    assert (c["retention_rate"] <= 1).all()
    members = table(real_wh, "fact_member_month")
    rfm = run("10", real_wh)
    assert rfm["members"].sum() == members["member_key"].nunique()
    assert rfm["amount"].sum() == pytest.approx(members["net_amount"].sum())


def test_queries_skip_when_tables_empty(sim_wh):  # noqa: F811
    counts = S.table_counts(sim_wh["wh"])
    assert not S.runnable(Q["09"], counts) and S.runnable(Q["01"], counts)   # 模拟数据没有会员
    md = S.report(sim_wh["wh"])
    assert md.count("## ") == len(Q) and "跳过" in md


def test_compare_helper_detects_differences(sim_wh):  # noqa: F811
    db = sim_wh["wh"]
    res = S.compare(db, lambda q: S.run(q, db))                     # 自己和自己比：全部一致
    assert all(r in ("一致", "跳过（缺少数据）") for _, r in res)

    def shifted(q):
        df = S.run(q, db)
        num = [c for c in df.columns if pd.api.types.is_float_dtype(df[c])]
        if num:
            df[num[0]] = df[num[0]] * 1.01
        return df
    assert any(r.startswith("不一致") for _, r in S.compare(db, shifted))


@pytest.mark.skipif(not __import__("os").environ.get("HUAJUIQ_PG_TEST_URL"), reason="没有设置测试用 PostgreSQL")
def test_postgres_matches_sqlite(sim_wh):  # noqa: F811
    """设置 HUAJUIQ_PG_TEST_URL 并安装 psycopg 后运行：把仓库写入 PostgreSQL，所有查询结果必须和 SQLite 一致。"""
    import os
    url = os.environ["HUAJUIQ_PG_TEST_URL"]
    W.write_postgres(W.build("sim", db=sim_wh["src"]), url)
    res = S.compare(sim_wh["wh"], lambda q: S.run_postgres(q, url))
    assert all(r in ("一致", "跳过（缺少数据）") for _, r in res), res


def test_period_report_matches_pandas(sim_wh):  # noqa: F811
    r = run("14", sim_wh["wh"])
    p = table(sim_wh["wh"], "dim_period")
    b = table(sim_wh["wh"], "bridge_period_date")
    d = table(sim_wh["wh"], "fact_store_day")
    exp = (b.merge(d, on="date_key").groupby("period_key")["net_amount"].sum())
    got = r.set_index("period_key")["sales"]
    assert len(r) == len(p)
    assert (got - exp.reindex(got.index)).abs().max() < 0.02
    for t, g in r.groupby("period_type", sort=False):
        g = g.reset_index(drop=True)
        assert pd.isna(g.loc[0, "prev_sales"])
        assert abs(g.loc[1, "prev_sales"] - g.loc[0, "sales"]) < 0.02
    # 季报总额 = 四个季度覆盖的天数的收银额
    q = r[r["period_type"] == "季报"]["sales"].sum()
    m = r[r["period_type"] == "月报"]["sales"].sum()
    assert abs(q - m) < 0.1                       # 模拟数据刚好 12 个完整月 = 4 个完整季度
