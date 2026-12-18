"""把清洗后的 CSV 导入 SQLite，并创建指标视图。

运行：python -m src.load_database
每次运行都会删除旧库并从头重建，保证结果只取决于输入数据。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

import config

# 导入顺序：先主数据，再事实表（外键依赖）
LOAD_ORDER = ["stores", "products", "holidays", "sales", "purchases", "expenses", "inventory_daily"]


def build_database(processed_dir: Path = config.PROCESSED_DIR,
                   db_path: Path = config.DB_PATH,
                   data_source: str = config.DATA_SOURCE) -> Path:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    con = sqlite3.connect(db_path)
    try:
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(config.SCHEMA_SQL.read_text(encoding="utf-8"))
        for table in LOAD_ORDER:
            df = pd.read_csv(Path(processed_dir) / f"{table}.csv", encoding="utf-8-sig")
            # if_exists="append"：写入 schema.sql 已建好的表，保留主键/外键/CHECK 约束
            df.to_sql(table, con, if_exists="append", index=False)
        con.executemany("INSERT INTO metadata(key, value) VALUES (?, ?)", [
            ("data_source", data_source),
            ("currency", config.CURRENCY),
            ("date_range", f"{config.START_DATE}~{config.END_DATE}"),
            ("seed", str(config.SEED)),
        ])
        con.executescript(config.VIEWS_SQL.read_text(encoding="utf-8"))
        problems = con.execute("PRAGMA foreign_key_check").fetchall()
        if problems:
            raise RuntimeError(f"外键检查失败：{problems[:5]}")
        con.commit()
    finally:
        con.close()
    return db_path


def main() -> None:
    path = build_database()
    con = sqlite3.connect(path)
    print(f"[load] 数据库已重建 → {path}")
    for t in LOAD_ORDER:
        n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        print(f"  {t:<16} {n:>7,} 行")
    con.close()


if __name__ == "__main__":
    main()
