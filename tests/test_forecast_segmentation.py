"""预测、分类、数据能力清单的测试。"""
import numpy as np
import pandas as pd
import pytest

from src import capabilities, forecast as F, segmentation as S


# ---------------- 预测 ----------------
def _daily(n_days=120, stores=("店1", "店2", "店3"), seed=0):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2026-01-01", periods=n_days, freq="D")
    rows = []
    for i, s in enumerate(stores):
        level = 1000 * (i + 1)
        for d in dates:
            weekly = 1.3 if d.day_of_week >= 5 else 1.0
            rows.append((d.strftime("%Y-%m-%d"), s, level * weekly * rng.lognormal(0, 0.05)))
    return pd.DataFrame(rows, columns=["date", "store", "y"])


def test_features_do_not_use_future_data():
    """把预测起点之后的销售额全部改掉，起点当天构造出的特征必须完全不变 → 没有时间泄漏。"""
    panel = F.make_panel(_daily())
    origin = pd.Timestamp("2026-03-01")
    before = F.build_samples(panel, [origin]).drop(columns=["y"])
    changed = panel.copy()
    changed.loc[changed["date"] > origin, "y"] *= 10
    after = F.build_samples(changed, [origin]).drop(columns=["y"])
    pd.testing.assert_frame_equal(before, after)


def test_baselines_are_computed_correctly():
    panel = F.make_panel(_daily())
    origin = pd.Timestamp("2026-03-01")
    s = F.build_samples(panel, [origin])
    one = panel[panel["store"] == "店1"].set_index("date")["y"]
    row = s[(s["store"] == "店1") & (s["h"] == 3)].iloc[0]
    assert row["mean7"] == pytest.approx(one.loc[:origin].iloc[-7:].mean())
    assert row["lag7"] == pytest.approx(one.loc[origin + pd.Timedelta(days=3 - 7)])


def test_run_end_to_end_and_honest_selection(full_db):
    import config
    from src import dashboard_data as D
    daily = D.sim_daily_store(full_db["db"]).rename(columns={"net_revenue": "y"})[["date", "store", "y"]]
    r = F.run(daily)
    assert set(r.test["method"]) == {"model", "naive_mean7", "seasonal_naive"}
    assert r.chosen == r.validation.sort_values("WAPE").iloc[0]["method"]   # 由验证期决定，不看测试期
    assert len(r.future) == 7 * r.info["stores"]
    assert pd.to_datetime(r.future["date"]).min() > pd.Timestamp(r.info["last_date"])
    assert (r.future["forecast"] >= 0).all()


def test_too_short_history_raises():
    with pytest.raises(ValueError, match="数据太短"):
        F.run(_daily(n_days=50))


# ---------------- 分类 ----------------
def test_abc_xyz():
    dates = pd.date_range("2026-01-01", periods=56, freq="D")
    rows = [(d, "大单品", 100.0) for d in dates] + [(d, "中单品", 30.0) for d in dates]
    rows += [(dates[0], "偶尔卖", 50.0)]                      # 只卖过一次 → 波动很大
    out = S.abc_xyz(pd.DataFrame(rows, columns=["date", "product", "amount"])).set_index("product")
    assert out["share"].sum() == pytest.approx(1)
    assert out.loc["大单品", "ABC"] == "A" and out.loc["大单品", "XYZ"] == "X"
    assert out.loc["偶尔卖", "XYZ"] == "Z"


def test_cluster_needs_enough_stores():
    f = pd.DataFrame({"store": list("abcde"), "x": range(5), "y": range(5)})
    out, info = S.cluster_stores(f)
    assert "note" in info and out["cluster"].isna().all()


def test_cluster_finds_two_clear_groups():
    rng = np.random.default_rng(1)
    f = pd.DataFrame({"store": [f"s{i}" for i in range(20)],
                      "日均销售额": np.r_[rng.normal(3000, 50, 10), rng.normal(1000, 50, 10)],
                      "外卖占比": np.r_[rng.normal(0.05, 0.01, 10), rng.normal(0.30, 0.01, 10)]})
    out, info = S.cluster_stores(f)
    assert info["k"] == 2
    assert out.loc[out["日均销售额"] > 2000, "cluster"].eq(1).all()      # 1 类 = 日均销售额更高的一类


def test_member_rfm_segments():
    # a 三个月都来、消费高；b 只在 6 月来过、消费高；c 最近两个月来、消费低；另外 5 名普通会员只在 8 月来过
    m = pd.DataFrame({"member_key": ["a"] * 3 + ["b", "c", "c"] + list("defgh"),
                      "month": ["06", "07", "08", "06", "08", "07"] + ["08"] * 5,
                      "net_amount": [500, 500, 500, 900, 10, 10] + [10] * 5})
    seg = S.member_rfm(m).set_index("member_key")["segment"]
    assert seg["a"] == "核心会员"
    assert seg["b"] == "高价值流失风险"
    assert seg["c"] == "活跃会员"


# ---------------- 数据能力清单 ----------------
def test_capabilities_simulated(full_db):
    ds, mods = capabilities.assess(full_db["db"], "sim")
    st = mods.set_index("分析功能")["状态"]
    assert st["销量预测（未来 7 天）"] == "可用"
    assert st["会员分层"] == "缺少数据"
    assert st["门店分群"] == "数据不足"            # 只有 5 家店
    assert st["多系统收入对账"] == "缺少数据"


def test_sample_company_files_are_recognized_and_fictional(tmp_path):
    """示例企业数据：每类文件都能按内容识别；只有虚构的示例品牌和地名。"""
    from src import sample_company
    from src.real.detect import detect_type
    sample_company.generate(tmp_path / "base", tmp_path / "upload")
    types = {detect_type(p)[0] for p in (tmp_path / "base").glob("*.xlsx")}
    assert types == {"pos", "member", "erp_sales", "erp_outbound", "pnl", "inventory", "store_info"}
    assert {detect_type(p)[0] for p in (tmp_path / "upload").glob("*.xlsx")} >= {"pos", "pnl"}
    reg = (tmp_path / "direct_stores.csv").read_text(encoding="utf-8")
    assert "东湖路" in reg and "演示" not in reg
