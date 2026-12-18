"""真实数据流水线测试（使用虚构的小文件，仓库里没有真实数据）。"""
import re
import sqlite3

import pandas as pd
import pytest

from src.real.build_real_db import build
from src.real import stores as S
from src.real.stores import best_match, match_direct, store_core
from tests.real_fixtures import make_fake_raw


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    base = tmp_path_factory.mktemp("real")
    make_fake_raw(base / "raw")
    result = build(raw_dir=base / "raw", db_path=base / "real.db",
                   processed_dir=base / "processed", out_dir=base / "out")
    return {"base": base, "db": base / "real.db", **result}


def q(db, sql):
    con = sqlite3.connect(db)
    try:
        return pd.read_sql(sql, con)
    finally:
        con.close()


# ---------------- 门店识别 ----------------
@pytest.mark.parametrize("name,core", [
    ("品牌（南京乙路店）", "南京乙路"), ("张某（丙市丁城戊路店）", "丙市丁城戊路"),
    ("0002-品牌（南京乙路店）", "南京乙路"), ("2.0某市某区新路", "某市某区新路"),
    ("品牌（某市菜场店)", "某市菜场")])
def test_store_core(name, core):
    assert store_core(name) == core


def test_direct_store_keywords(tmp_path):
    f = tmp_path / "direct_stores.csv"
    f.write_text("store_id,alias,keywords\nD04,直营店4,甲湖|甲湖东路\n", encoding="utf-8")
    S.load_registry(f)
    assert match_direct("[004]甲湖店") == match_direct("甲湖路商品") == "D04"
    assert match_direct("品牌（某市甲乙路店）") is None


def test_missing_registry_gives_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="直营门店登记表"):
        S.load_registry(tmp_path / "nope.csv")


def test_matching_is_conservative():
    cands = ["甲市丙城丁路", "乙市某区清风路", "甲市某区分龙岗"]
    assert best_match("丙城丁路", cands)[0] == "甲市丙城丁路"         # 包含关系
    assert best_match("乙市某区青风路", cands)[0] == "乙市某区清风路"     # 1 个错别字
    assert best_match("甲市某区新龙路", cands)[0] is None             # 差 2 个字：不同门店，不误配
    assert best_match("甲市丙城青云", cands)[0] is None


# ---------------- 收银流水 ----------------
def test_identical_lines_are_kept(real):
    """同一张票两行完全相同的鸭头都是真实销售，必须保留。"""
    df = q(real["db"], "SELECT * FROM pos_sales WHERE product_name = '鸭头'")
    assert len(df) == 2 and df["net_amount"].sum() == pytest.approx(12)


def test_ticket_key_is_store_scoped(real):
    df = q(real["db"], "SELECT DISTINCT ticket_key FROM pos_sales WHERE ticket_key LIKE '%|0001'")
    assert len(df) == 3                                   # 三家店各自的 0001 号小票


def test_units_refund_channel(real):
    df = q(real["db"], "SELECT * FROM pos_sales WHERE store_id = 'D01'")
    assert df.loc[df.product_name == "酱牛肉", "qty_kg"].tolist() == pytest.approx([1.0, 0.5, -0.25])
    assert df["is_refund"].sum() == 1
    assert df.loc[df.channel == "外卖", "net_amount"].sum() == pytest.approx(100)
    assert df["net_amount"].sum() == pytest.approx(262)   # 200 + 6 + 6 + 100 - 50


# ---------------- 隐私 ----------------
def test_no_personal_data_in_database(real):
    con = sqlite3.connect(real["db"])
    texts = []
    hash_cols = {"md5", "member_key"}          # 随机的校验码/匿名编号，可能碰巧含有一串数字，不参与手机号检查
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        cur = con.execute(f"SELECT * FROM {t}")
        names = [d[0] for d in cur.description]
        for row in cur:
            texts += [str(v) for n, v in zip(names, row) if isinstance(v, str) and n not in hash_cols]
    cols = [c[1] for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
            for c in con.execute(f"PRAGMA table_info({t})")]
    con.close()
    blob = " ".join(texts)
    assert not re.search(r"(?<![0-9A-Za-z])1[3-9]\d{9}(?![0-9A-Za-z])", blob)   # 独立出现的 11 位手机号
    for word in ("王先生", "张某", "经手人乙", "制单人丙", "收银员甲", "5000/2000"):
        assert word not in blob
    assert not {"会员姓名", "手机号码", "phone", "member_name"} & set(cols)
    m = q(real["db"], "SELECT member_key FROM member_sales")
    assert m["member_key"].str.fullmatch(r"[0-9a-f]{12}").all()


# ---------------- 批发：先聚合再关联 ----------------
def test_wholesale_no_double_count(real):
    ws = q(real["db"], "SELECT * FROM wholesale_sales")
    assert len(ws) == 1                                   # 两行同单同货 → 聚合成一行
    assert ws["amount_incl_tax"].iloc[0] == pytest.approx(2000)
    assert ws["cost_amount"].iloc[0] == pytest.approx(1700)   # 若直接 JOIN 会算成 3400
    assert ws["customer_type"].iloc[0] == "加盟"


def test_duplicate_file_read_once(real):
    files = q(real["db"], "SELECT * FROM source_files WHERE file_type = 'pnl'")
    assert len(files) == 1


def test_store_info_matched_by_containment(real):
    s = q(real["db"], "SELECT * FROM stores WHERE real_name LIKE '%戊路%'")
    assert s["annual_rent"].iloc[0] == 52000 and s["store_type"].iloc[0] == "加盟"


# ---------------- 对账 ----------------
def test_reconciliation_flags_difference(real):
    rev = real["recon"]["revenue"].set_index("store_id")
    assert rev.loc["D01", "diff_pnl"] == pytest.approx(250 - 262)
    assert rev.loc["D01", "status_pnl"] == "需核查"           # (250-262)/262 = -4.6% > 3%
    assert rev.loc["D02", "status_pnl"] == "一致"
    assert rev.loc["D01", "implied_takeaway_fee"] == pytest.approx(12 / 100)


def test_inventory_identity_check(real):
    inv = real["recon"]["inventory"].set_index(["store_id", "kind"])
    assert inv.loc[("D01", "商品"), "status"] == "平衡"       # 100+200-150-5-5 = 140
    assert inv.loc[("D01", "日杂"), "status"] == "不平衡"
    assert inv.loc[("D01", "日杂"), "diff"] == pytest.approx(100)


def test_reports_use_aliases_only(real):
    text = (real["base"] / "out" / "reconciliation_report.md").read_text(encoding="utf-8")
    assert "直营店1" in text and "甲街" not in text and "乙路" not in text
