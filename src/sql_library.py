"""SQL 分析库：sql/ 文件夹里每个 .sql 文件回答一个业务问题，在分析数据仓库（星型模型）上运行。

每个文件开头的注释写明：
    -- 问题：……   业务问题
    -- 用到：……   用到的 SQL 技巧（CTE、窗口函数……）
    -- 怎么看：…… 结果怎么解读
同一份 SQL 不用改就能在 SQLite 和 PostgreSQL 上运行（只用两边都支持的写法）。

用法：
    python -m src.sql_library --source sim          # 在 SQLite 仓库上运行全部查询，生成结果报告
    python -m src.sql_library --source sim --postgres "postgresql://用户:密码@主机:5432/数据库"
        # 在 PostgreSQL 上运行同样的查询，并和 SQLite 的结果逐个数值核对（需要 pip install "psycopg[binary]"）
"""
from __future__ import annotations

import argparse
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

import config

SQL_DIR = config.ROOT / "sql"


@dataclass
class Query:
    file: str
    title: str
    question: str
    techniques: str
    reading: str
    sql: str


def _field(text: str, name: str) -> str:
    """取注释里某一项（可能跨多行，直到下一个“xx：”开头的注释行或 SQL 开始）。"""
    lines, on = [], False
    for line in text.splitlines():
        if not line.startswith("--"):
            if on:
                break
            continue
        body = line[2:].strip()
        if body.startswith(name + "："):
            on = True
            lines.append(body[len(name) + 1:].strip())
        elif on and re.match(r"^[\u4e00-\u9fff]{2,4}：", body):
            break
        elif on:
            lines.append(body)
    return " ".join(x for x in lines if x)


def load_queries(folder: Path = SQL_DIR) -> list[Query]:
    out = []
    for p in sorted(Path(folder).glob("*.sql")):
        text = p.read_text(encoding="utf-8")
        q = _field(text, "问题")
        out.append(Query(p.name, re.sub(r"^\d+_", "", p.stem), q, _field(text, "用到"), _field(text, "怎么看"), text))
    return out


def needs(q: Query) -> set[str]:
    """查询用到了哪些表（用来判断当前数据能不能跑这个查询）。"""
    return set(re.findall(r"\b((?:fact|dim)_[a-z_]+)\b", q.sql))


def runnable(q: Query, counts: dict[str, int]) -> bool:
    return all(counts.get(t, 0) > 0 for t in needs(q) if t.startswith("fact_"))


def run(q: Query, db: Path) -> pd.DataFrame:
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        return pd.read_sql(q.sql, con)
    finally:
        con.close()


def table_counts(db: Path) -> dict[str, int]:
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {n: con.execute(f"SELECT COUNT(*) FROM {n}").fetchone()[0] for n in names}
    finally:
        con.close()


def to_markdown(df: pd.DataFrame) -> str:
    """简单的 Markdown 表格（不依赖额外的包）。"""
    cols = [str(c) for c in df.columns]
    rows = [["" if pd.isna(v) else str(v) for v in r] for r in df.itertuples(index=False)]
    return "\n".join(["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)] +
                     ["| " + " | ".join(r) + " |" for r in rows])


def report(db: Path, max_rows: int = 15) -> str:
    """在仓库上运行全部查询，生成 Markdown 结果报告。"""
    counts = table_counts(db)
    meta = dict(sqlite3.connect(db).execute("SELECT key, value FROM warehouse_meta").fetchall())
    lines = ["# SQL 分析结果", "", f"> 数据：{meta.get('source')}；金额单位：{meta.get('amounts')}", ""]
    for q in load_queries():
        lines += [f"## {q.file}", "", f"**问题**：{q.question}", "", f"**用到**：{q.techniques}", ""]
        if not runnable(q, counts):
            lines += ["_当前数据缺少这个查询需要的表，跳过。_", ""]
            continue
        df = run(q, db)
        show = df.head(max_rows).copy()
        for c in show.columns:
            if pd.api.types.is_float_dtype(show[c]):
                show[c] = show[c].map(lambda v: "" if pd.isna(v) else f"{v:,.4f}" if abs(v) < 10 else f"{v:,.0f}")
        lines += [to_markdown(show),
                  "", f"_共 {len(df)} 行{'，只显示前 ' + str(max_rows) + ' 行' if len(df) > max_rows else ''}。_",
                  "", f"**怎么看**：{q.reading}", ""]
    return "\n".join(lines)


def run_postgres(q: Query, url: str, schema: str = "huajuiq") -> pd.DataFrame:
    import psycopg
    with psycopg.connect(url, options=f"-c search_path={schema}") as con:
        cur = con.execute(q.sql)
        cols = [d.name for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def same_result(a: pd.DataFrame, b: pd.DataFrame, rtol: float = 1e-6, atol: float = 0.006) -> list[str]:
    """逐列比较两个查询结果，返回不一致的列（空列表 = 完全一致）。数字按容差比较，文字逐个比较。"""
    import numpy as np
    if a.shape != b.shape or list(a.columns) != list(b.columns):
        return [f"形状不同 {a.shape} vs {b.shape}"]
    bad = []
    for c in a.columns:
        x, y = a[c], b[c]
        nx, ny = pd.to_numeric(x, errors="coerce"), pd.to_numeric(y, errors="coerce")
        if nx.notna().sum() == x.notna().sum() and ny.notna().sum() == y.notna().sum() and x.notna().any():
            if not np.allclose(nx.to_numpy(float), ny.to_numpy(float), rtol=rtol, atol=atol, equal_nan=True):
                bad.append(c)
        elif not (x.fillna("").astype(str).to_numpy() == y.fillna("").astype(str).to_numpy()).all():
            bad.append(c)
    return bad


def compare(db: Path, pg_runner) -> list[tuple[str, str]]:
    """在 SQLite 仓库和另一个数据库（pg_runner(query) → DataFrame）上运行全部查询并核对。"""
    counts = table_counts(db)
    out = []
    for q in load_queries():
        if not runnable(q, counts):
            out.append((q.file, "跳过（缺少数据）"))
            continue
        try:
            bad = same_result(run(q, db), pg_runner(q))
            out.append((q.file, "一致" if not bad else f"不一致：{bad}"))
        except Exception as e:                                # noqa: BLE001
            out.append((q.file, f"出错：{type(e).__name__}: {str(e)[:150]}"))
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="运行 sql/ 里的全部分析查询")
    ap.add_argument("--source", choices=["sim", "real"], default="sim")
    from src.agent.llm import load_env
    load_env()
    import os
    ap.add_argument("--postgres", default=os.environ.get("HUAJUIQ_PG_URL"),
                    help="PostgreSQL 连接地址（默认读 .env 里的 HUAJUIQ_PG_URL）：在 PostgreSQL 上运行并和 SQLite 核对")
    a = ap.parse_args(argv)
    db = config.OUTPUT_DIR / "warehouse" / a.source / "warehouse.db"
    if not db.exists():
        raise SystemExit(f"还没有数据仓库，请先运行：python -m src.warehouse --source {a.source}")
    out = db.parent / "sql_results.md"
    out.write_text(report(db), encoding="utf-8")
    print(f"[sql] 已运行 {len(load_queries())} 个查询 → {out}")
    if a.postgres:
        res = compare(db, lambda q: run_postgres(q, a.postgres))
        for f, r in res:
            print(f"  {f:<36} {r}")
        n_ok = sum(r == "一致" for _, r in res)
        print(f"[sql] PostgreSQL 与 SQLite 结果一致：{n_ok} / {sum(not r.startswith('跳过') for _, r in res)}")


if __name__ == "__main__":
    main()
