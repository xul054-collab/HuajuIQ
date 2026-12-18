"""分析数据仓库（星型模型）：数字和业务库对得上、外键完整、日期连续、脱敏有效。"""
import sqlite3

import pandas as pd
import pytest

from src import dashboard_data as D
from src import warehouse as W
from src.real.build_real_db import build as build_real_db
from src.real.stores import brand_words, redact
from tests.real_fixtures import make_fake_raw


def q(db, sql):
    con = sqlite3.connect(db)
    try:
        return pd.read_sql(sql, con)
    finally:
        con.close()


@pytest.fixture(scope="module")
def sim_wh(full_db, tmp_path_factory):
    out = tmp_path_factory.mktemp("wh_sim")
    r = W.export("sim", out_dir=out, db=full_db["db"])
    return dict(r=r, wh=out / "warehouse.db", src=full_db["db"], out=out)


@pytest.fixture(scope="module")
def real_db(tmp_path_factory):
    base = tmp_path_factory.mktemp("wh_real_src")
    make_fake_raw(base / "raw")
    build_real_db(raw_dir=base / "raw", db_path=base / "real.db", processed_dir=base / "p", out_dir=base / "o")
    return base / "real.db"


def test_ddl_has_same_tables_in_both_dialects():
    lite, pg = W.ddl("sqlite"), W.ddl("postgres", "huajuiq")
    for t in W.TABLES:
        assert f"CREATE TABLE {t} (" in lite and f"CREATE TABLE huajuiq.{t} (" in pg
    assert "NUMERIC(24,10)" in pg and "DATE" in pg and "BOOLEAN" in pg
    assert "FOREIGN KEY (store_key) REFERENCES huajuiq.dim_store(store_key)" in pg


def test_sim_sales_totals_match_source(sim_wh):
    src = q(sim_wh["src"], "SELECT SUM(net_revenue) AS n, SUM(cogs) AS c, SUM(quantity) AS qty FROM sales").iloc[0]
    wh = q(sim_wh["wh"], "SELECT SUM(net_amount) AS n, SUM(cost_amount) AS c, SUM(quantity) AS qty FROM fact_sales").iloc[0]
    assert wh["n"] == pytest.approx(src["n"]) and wh["c"] == pytest.approx(src["c"]) and wh["qty"] == pytest.approx(src["qty"])
    day = q(sim_wh["wh"], "SELECT SUM(net_amount) AS n FROM fact_store_day").iloc[0]["n"]
    assert day == pytest.approx(src["n"])                                     # 日汇总和明细一致


def test_sim_month_pnl_matches_view(sim_wh):
    v = q(sim_wh["src"], "SELECT store_id, month, net_revenue, operating_profit, opex, labor, rent FROM v_store_monthly")
    f = q(sim_wh["wh"], "SELECT * FROM fact_store_month")
    m = v.merge(f, left_on=["store_id", "month"], right_on=["store_key", "month_key"])
    assert len(m) == len(v) == len(f)
    assert (m["net_revenue"] - m["revenue"]).abs().max() < 0.01
    assert (m["operating_profit_x"] - m["operating_profit_y"]).abs().max() < 0.01
    assert (m["labor_x"] + m["rent_x"] + m["other_opex"] - m["opex_x"]).abs().max() < 0.01  # 费用拆分加起来等于合计


def test_foreign_keys_and_continuous_dates(sim_wh):
    con = sqlite3.connect(sim_wh["wh"])
    try:
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        con.close()
    d = pd.to_datetime(q(sim_wh["wh"], "SELECT date_key FROM dim_date ORDER BY date_key")["date_key"])
    assert (d.diff().dropna() == pd.Timedelta(days=1)).all()                  # 没有断档
    f = q(sim_wh["wh"], "SELECT MIN(date_key) a, MAX(date_key) b FROM fact_forecast").iloc[0]
    assert f["b"] <= d.max().strftime("%Y-%m-%d")                              # 预测日期也在日期维度里
    dd = q(sim_wh["wh"], "SELECT * FROM dim_date WHERE date_key = '2026-01-05'").iloc[0]
    assert dd["weekday"] == 1 and dd["week_start"] == "2026-01-05" and dd["is_weekend"] == 0


def test_outputs_for_powerbi_and_postgres(sim_wh):
    out = sim_wh["out"]
    for t in W.TABLES:
        csv = out / "csv" / f"{t}.csv"
        assert csv.exists() and csv.read_bytes()[:3] == b"\xef\xbb\xbf"          # 带 BOM，中文不乱码
    load = (out / "postgres" / "02_load.sql").read_text(encoding="utf-8")
    assert load.count("\\copy huajuiq.") == len(W.TABLES)
    assert sim_wh["r"]["counts"]["fact_alert"] > 0 and sim_wh["r"]["counts"]["fact_forecast"] == 35


def test_real_masked_and_brand_hidden(real_db, tmp_path):
    t = W.build("real", mask=True, db=real_db)
    raw = D._read(real_db, "SELECT SUM(net_amount) AS n FROM pos_sales").iloc[0]["n"]
    assert t["fact_sales"]["net_amount"].sum() != pytest.approx(raw)            # 金额已指数化
    assert t["dim_store"]["store_name"].str.match(r"^(直营店\d+|加盟店F\d+)$").all()
    assert "real_name" not in t["dim_store"]
    assert t["_meta"].set_index("key").loc["amounts", "value"].startswith("指数")
    unmasked = W.build("real", mask=False, db=real_db)
    assert unmasked["fact_sales"]["net_amount"].sum() == pytest.approx(raw)


def test_brand_words_only_from_shared_prefixes():
    names = ["好味（甲街店）", "好味（乙路店）", "张三（丙路店）", "[003]好味（丁路店）"]
    w = brand_words(names)
    assert "好味" in w and "张三" not in w                                      # 个人姓名只出现一次，不算品牌
    assert redact("好味牛肉礼盒", w) == "品牌牛肉礼盒"


def test_periods_are_complete_and_bridge_matches(sim_wh):
    """周报 / 月报 / 季报：只含完整期间；桥表里每一期的天数 = days；上期序号连续。"""
    con = sqlite3.connect(sim_wh["wh"])
    try:
        p = pd.read_sql("SELECT * FROM dim_period", con)
        b = pd.read_sql("SELECT * FROM bridge_period_date", con)
        days = pd.read_sql("SELECT MIN(date_key) AS a, MAX(date_key) AS z FROM fact_store_day", con).iloc[0]
    finally:
        con.close()
    assert set(p["period_type"]) <= {"周报", "月报", "季报"}
    assert (p["period_start"] >= days["a"]).all() and (p["period_end"] <= days["z"]).all()
    assert b.groupby("period_key").size().reindex(p["period_key"]).tolist() == p["days"].tolist()
    w = p[p["period_type"] == "周报"]
    assert (w["days"] == 7).all() and pd.to_datetime(w["period_start"]).dt.day_of_week.eq(0).all()
    for _, g in p.groupby("period_type"):
        assert g.sort_values("period_start")["period_seq"].tolist() == list(range(1, len(g) + 1))
    m = p[p["period_type"] == "月报"]
    assert m["period_key"].str.fullmatch(r"\d{4}-\d{2}").all()


def test_period_helper_drops_partial_periods():
    dd = W.dim_date(pd.Series(pd.date_range("2025-01-15", "2025-04-03").strftime("%Y-%m-%d")))
    p, b = W.dim_period(dd, "2025-01-15", "2025-04-03")
    assert p[p["period_type"] == "月报"]["period_key"].tolist() == ["2025-02", "2025-03"]
    assert p[p["period_type"] == "季报"].empty                     # Q1 从 1/15 开始，不完整
    assert p[p["period_type"] == "周报"]["period_start"].iloc[0] == "2025-01-20"   # 第一个完整周一
    assert len(b) == p["days"].sum()


def test_alert_severity_english_with_rank(sim_wh):
    con = sqlite3.connect(sim_wh["wh"])
    try:
        a = pd.read_sql("SELECT severity, severity_rank FROM fact_alert", con)
    finally:
        con.close()
    assert set(a["severity"]) <= {"High", "Mid", "Low"}
    assert (a["severity"].map(W.SEVERITY_RANK) == a["severity_rank"]).all()
