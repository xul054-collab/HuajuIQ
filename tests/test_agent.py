"""AI 助手（规则模式）：意图识别、参数解析、数字都来自工具、隐藏金额时不泄露金额。"""
import inspect
import re

import pandas as pd
import pytest

from src import anomaly
from src import dashboard_data as D
from src.agent.router import answer, normalize_store, route
from src.agent.tools import TOOL_SPECS, Toolbox, parse_month
from src.real.build_real_db import build
from tests.real_fixtures import make_fake_raw


def loader(mode, db):
    """测试用的取数函数：把数据库路径显式传进去（网页里用的是带缓存的版本）。"""
    def load(name, *a):
        if name == "alerts":
            return anomaly.detect_sim(db) if mode == D.SIM else anomaly.detect_real(db)
        if name == "run_forecast":
            from src import forecast
            daily = (D.sim_daily_store(db).rename(columns={"net_revenue": "y"}) if mode == D.SIM else
                     D.real_pos_daily(db).rename(columns={"net_amount": "y"}))
            return forecast.run(daily[["date", "store", "y"]])
        if name == "abc_table":
            from src.segmentation import ABC_ADVICE, abc_xyz
            out = abc_xyz(D.sim_product_lines(db) if mode == D.SIM else D.real_product_lines("直营", db=db))
            out["建议"] = out["class"].map(ABC_ADVICE)
            return out
        if name == "capability_report":
            from src.capabilities import assess
            return assess(db, "sim" if mode == D.SIM else "real")
        fn = getattr(D, name)
        return fn(*a, db=db) if "db" in inspect.signature(fn).parameters else fn(*a)
    return load


@pytest.fixture(scope="module")
def sim_tb(full_db):
    return Toolbox(D.SIM, D.Masker(False), loader(D.SIM, full_db["db"]))


@pytest.fixture(scope="module")
def real_db(tmp_path_factory):
    base = tmp_path_factory.mktemp("agent_real")
    make_fake_raw(base / "raw")
    build(raw_dir=base / "raw", db_path=base / "real.db", processed_dir=base / "p", out_dir=base / "o")
    return base / "real.db"


def test_parse_month_and_store():
    months = ["2026-04", "2026-05", "2026-06"]
    assert parse_month("5月为什么亏损", months) == "2026-05"
    assert parse_month("2026年4月的情况", months) == "2026-04"
    assert parse_month("上个月怎么样", months) == "2026-05"
    assert parse_month("最近怎么样", months) is None
    assert parse_month("12月", months) is None                         # 数据里没有的月份
    stores = ["门店A", "门店B", "直营店1", "直营店12"]
    assert normalize_store("A店下周会卖多少", stores) == "门店A"
    assert normalize_store("直营店12怎么样", stores) == "直营店12"       # 长名字优先，不会认成直营店1
    assert normalize_store("直营1最近有问题吗", stores) == "直营店1"
    assert normalize_store("哪家店最好", stores) is None


@pytest.mark.parametrize("q, tool", [
    ("最近经营情况怎么样？", "kpi_overview"),
    ("哪家门店利润最高？", "store_ranking"),
    ("最近有哪些需要关注的问题？", "list_alerts"),
    ("利润为什么下降？", "explain_profit_change"),
    ("预测下周的销售额", "sales_forecast"),
    ("哪些是主力商品？", "product_abc"),
    ("收银和报表对账有什么差异", "reconciliation_status"),
    ("现在有哪些数据", "data_coverage"),
])
def test_route_intents(sim_tb, q, tool):
    assert route(q, sim_tb)[0][0] == tool


def test_ranking_metric_from_question(sim_tb):
    assert route("哪家店毛利率最低", sim_tb)[0][1]["metric"] == "gross_margin"
    assert route("哪家店收入最高", sim_tb)[0][1]["metric"] == "revenue"


def test_every_tool_runs_and_has_spec(sim_tb):
    for name in TOOL_SPECS:
        r = sim_tb.run(name)
        assert r.facts and r.name == name


def test_profit_explanation_adds_up(sim_tb):
    """利润变化拆解：三部分加起来必须等于经营利润的实际变化。"""
    m = sim_tb.latest_decline_month()
    r = sim_tb.explain_profit_change(month=m)
    cm = sim_tb.company_month().set_index("month")
    prev = cm.index[cm.index.get_loc(m) - 1]
    actual = cm.loc[m, "operating_profit"] - cm.loc[prev, "operating_profit"]
    assert r.table["对经营利润的影响"].sum() == pytest.approx(actual, abs=1)
    assert "毛利率" in r.facts[1]


def test_why_profit_down_finds_the_injected_may_promotion(sim_tb):
    """模拟数据在 5 月注入了大促（毛利率下降）。不说月份问“为什么下降”，应找到 5 月并归因到毛利率。"""
    a = answer("利润为什么下降？", sim_tb)
    assert "2026-05" in a.text and "影响最大的是“毛利率变化”" in a.text


def test_numbers_in_answer_come_from_tools(sim_tb):
    a = answer("哪家门店收入最高", sim_tb)
    t = a.results[0].table
    best = t.sort_values("收入", ascending=False).iloc[0]
    assert best["门店"] in a.text and f"¥{best['收入']:,.0f}" in a.text


def test_greeting_and_unknown_month(sim_tb):
    assert "可以回答" in answer("你好", sim_tb).text
    assert "数据里没有" in answer("2030年1月怎么样", sim_tb).text


def test_real_masked_answers_hide_amounts(real_db):
    tb = Toolbox(D.REAL, D.real_masker(True, real_db), loader(D.REAL, real_db))
    for q in ["最近经营情况怎么样？", "哪家门店利润最高？", "利润为什么下降？", "最近有哪些需要关注的问题？",
              "预测下周的销售额", "对账有什么差异"]:
        a = answer(q, tb)
        assert "¥" not in a.text, q
        for r in a.results:                                    # 依据表里也不能有原始金额
            if r.table is not None and "收入" in r.table:
                assert r.table["收入"].max() < 1000, q
    assert all("加盟" not in s or re.fullmatch(r"加盟店F\d+", s) for s in tb.stores())   # 只出现别名


def test_parse_period():
    from src.agent.tools import parse_period
    months = [f"2025-{i:02d}" for i in range(7, 13)] + [f"2026-{i:02d}" for i in range(1, 7)]
    assert parse_period("分析一下2026上半年的财报", months) == ("2026-01", "2026-06")
    assert parse_period("第二季度怎么样", months) == ("2026-04", "2026-06")
    assert parse_period("Q3", months) == ("2026-07", "2026-09")
    assert parse_period("3月到5月", months) == ("2026-03", "2026-05")
    assert parse_period("5月为什么亏损", months) is None


def test_period_summary_adds_up_and_handles_gaps(sim_tb):
    r = sim_tb.period_summary("2026-01", "2026-06")
    cm = sim_tb.company_month().set_index("month").loc["2026-01":"2026-06"]
    assert f"¥{cm['revenue'].sum():,.0f}" in r.facts[0] and "2026-05" in " ".join(r.facts)   # 5 月亏损被点名
    assert "没有数据" in sim_tb.period_summary("2030-01", "2030-03").facts[0]
    assert "只覆盖" in " ".join(sim_tb.period_summary("2025-01", "2025-12").facts)
    assert route("2026上半年怎么样", sim_tb)[0][0] == "period_summary"


def test_markdown_fix():
    from src.agent.llm import fix_markdown
    assert fix_markdown("**结论：**上半年") == "**结论**：上半年"
