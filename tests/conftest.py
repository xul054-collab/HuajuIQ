"""测试共用的夹具（fixture）。

full_db：在临时目录里完整跑一遍 生成 → 清洗 → 导入，测试不依赖、也不改动你本地的 database/huajuiq.db。
mini_db：手工构造的极小数据集，用于“手算 vs SQL”核对。
"""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from src import clean_data, generate_data, load_database  # noqa: E402


@pytest.fixture(autouse=True)
def local_version(monkeypatch):
    """测试默认按“本地完整版”运行。演示包、公开网站版、空白上传版里有标记文件，
    这里先统一关掉；需要测试这些版本的用例会自己再打开。"""
    monkeypatch.setattr(config, "DEMO_MODE", False)
    monkeypatch.setattr(config, "PUBLIC_SITE", False)
    monkeypatch.setattr(config, "UPLOAD_ONLY", False)
    config.use_session_dir(None)


@pytest.fixture(scope="session")
def full_db(tmp_path_factory):
    base = tmp_path_factory.mktemp("pipeline")
    export_dir = base / "synthetic" / "raw_export"
    generate_data.main(out_dir=export_dir, seed=config.SEED)
    report = clean_data.main(src_dir=export_dir, out_dir=base / "processed", report_dir=base / "outputs")
    db = load_database.build_database(processed_dir=base / "processed", db_path=base / "test.db")
    return {"db": db, "base": base, "report": report, "export_dir": export_dir}


@pytest.fixture()
def mini_db(tmp_path):
    """手工小样本：
    S01：销售 2 行（门店 2kg×100、外卖 1kg×100）+ 退货 0.5kg；费用 2 行（房租 100、人工 50）
    S02：促销 3kg×100×(1-20%)；费用 1 行（营销 20）
    S03：当月无销售，仅房租 30
    """
    db = tmp_path / "mini.db"
    con = sqlite3.connect(db)
    con.executescript(config.SCHEMA_SQL.read_text(encoding="utf-8"))
    con.executemany("INSERT INTO stores VALUES (?,?,?,?)", [
        ("S01", "门店A", "城东", "2020-01-01"), ("S02", "门店B", "城西", "2020-01-01"),
        ("S03", "门店C", "城南", "2020-01-01")])
    con.execute("INSERT INTO products VALUES ('P01','牛腱','鲜切','kg',3)")
    con.executemany("INSERT INTO sales VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
        ("SA1", "2026-01-05", "S01", "P01", "门店", 2.0, 100, 0.0, 200.0, 120.0, 0, 0),
        ("SA2", "2026-01-05", "S01", "P01", "外卖", 1.0, 100, 0.0, 100.0, 60.0, 0, 0),
        ("SA3", "2026-01-06", "S01", "P01", "门店", -0.5, 100, 0.0, -50.0, -30.0, 0, 1),
        ("SA4", "2026-01-05", "S02", "P01", "门店", 3.0, 100, 0.2, 240.0, 180.0, 1, 0),
    ])
    con.executemany("INSERT INTO expenses VALUES (?,?,?,?,?)", [
        ("EX1", "2026-01-01", "S01", "房租", 100.0), ("EX2", "2026-01-31", "S01", "人工", 50.0),
        ("EX3", "2026-01-05", "S02", "营销", 20.0), ("EX4", "2026-01-01", "S03", "房租", 30.0),
    ])
    con.execute("INSERT INTO metadata VALUES ('data_source', 'TEST')")
    con.executescript(config.VIEWS_SQL.read_text(encoding="utf-8"))
    con.commit()
    con.close()
    return db
