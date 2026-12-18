"""看板数据层测试：模拟库 + 虚构的真实格式库。"""
import pandas as pd
import pytest

from src import dashboard_data as D
from src.real.build_real_db import build
from tests.real_fixtures import make_fake_raw


@pytest.fixture(scope="module")
def fake_real_db(tmp_path_factory):
    base = tmp_path_factory.mktemp("dash_real")
    make_fake_raw(base / "raw")
    build(raw_dir=base / "raw", db_path=base / "real.db", processed_dir=base / "p", out_dir=base / "o")
    return base / "real.db"


def test_masker_turns_amounts_into_index():
    df = pd.DataFrame({"revenue": [200.0, 300.0], "margin": [0.3, 0.4]})
    m = D.Masker(True, 200.0)
    out = m.apply(df, ["revenue"])
    assert out["revenue"].tolist() == [100.0, 150.0]
    assert out["margin"].tolist() == [0.3, 0.4]          # 比率不变
    assert df["revenue"].tolist() == [200.0, 300.0]      # 原数据不被修改
    assert D.Masker(False).apply(df, ["revenue"]) is df


def test_available_modes(tmp_path, full_db):
    assert D.available_modes(sim_db=full_db["db"], real_db=tmp_path / "none.db") == [D.SIM]
    assert D.available_modes(sim_db=tmp_path / "a", real_db=tmp_path / "b") == []


def test_sim_queries(full_db):
    db = full_db["db"]
    assert len(D.sim_company_monthly(db)) == 12
    daily = D.sim_daily_store(db)
    assert daily["store"].nunique() == 5


def test_real_queries_use_aliases_only(fake_real_db):
    pnl = D.real_direct_pnl(fake_real_db)
    assert set(pnl["store"]) <= {"直营店1", "直营店2"}
    assert pnl.loc[pnl.store == "直营店1", "gross_margin"].iloc[0] == pytest.approx(100 / 250)
    daily = D.real_pos_daily(fake_real_db)
    assert not daily["store"].str.contains("甲街|乙路|戊路").any()
    f = D.real_franchise_ranking(fake_real_db)
    assert f["store"].str.startswith("加盟店").all()


def test_real_masker_base_is_first_month_direct_pos(fake_real_db):
    m = D.real_masker(True, fake_real_db)
    assert m.base == pytest.approx(262 + 100)            # 直营店1 262 + 直营店2 100
    assert D.real_masker(False, fake_real_db).enabled is False


def test_demo_mode_labels_sample_company(monkeypatch):
    import config
    monkeypatch.setattr(config, "DEMO_MODE", False)
    assert D.mode_label(D.REAL) == D.REAL
    monkeypatch.setattr(config, "DEMO_MODE", True)
    assert D.mode_label(D.REAL) == "示例企业数据（虚构）" and D.mode_label(D.SIM) == D.SIM


def test_insight_found_from_data_not_hardcoded():
    m = pd.DataFrame({"month": ["2026-01", "2026-02", "2026-03"], "revenue": [100.0, 120.0, 130.0],
                      "gross_profit": [40.0, 30.0, 52.0], "operating_profit": [10.0, -5.0, 12.0]})
    out = D.insight_revenue_up_profit_down(m)
    assert len(out) == 1 and out[0].startswith("2026-02") and "毛利率" in out[0]
    hidden = D.insight_revenue_up_profit_down(m, show_amounts=False)[0]
    assert "由盈转亏" in hidden and "10" not in hidden.split("，")[1]


def test_store_features_named_after_largest_category(fake_real_db):
    f = D.real_store_features(min_days=1, db=fake_real_db)
    # 虚构数据里销售额最大的品类是“牛肉产品”，列名来自数据而不是写死
    assert "牛肉产品占比" in f.columns
    assert "团购占比" not in f.columns                    # 虚构数据里没有团购 → 自动去掉
