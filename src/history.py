"""“记忆”：上传记录和历史报告版本，保存在本地 data/raw/history.db（不提交 Git）。

- 主数据库 huajuiq_real.db 每次都会重建，而这里的记录会一直保留；
- 同一个月、同一岗位、同一范围的报告：内容变了才新增一个版本，内容没变就不重复保存。
"""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uploaded_at TEXT NOT NULL,
    file_name   TEXT NOT NULL,
    md5         TEXT,
    type_name   TEXT,
    status      TEXT NOT NULL,          -- 已入库 / 未识别 / 重复文件
    note        TEXT
);
CREATE TABLE IF NOT EXISTS reports (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    month         TEXT NOT NULL,
    role          TEXT NOT NULL,        -- 管理层 / 店长 / 财务 / 采购与供应链
    scope         TEXT NOT NULL,        -- 全公司 或 门店代号
    version       INTEGER NOT NULL,
    content_hash  TEXT NOT NULL,
    generated_at  TEXT NOT NULL,
    path_internal TEXT NOT NULL,        -- 内部版（真实金额）
    path_masked   TEXT NOT NULL,        -- 脱敏版（金额指数化）
    UNIQUE (month, role, scope, version)
);
"""


def _con(db: Path) -> sqlite3.Connection:
    Path(db).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    return con


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def record_upload(db: Path, file_name: str, md5: str | None, type_name: str | None, status: str,
                  note: str = "") -> None:
    con = _con(db)
    try:
        con.execute("INSERT INTO uploads (uploaded_at, file_name, md5, type_name, status, note) VALUES (?,?,?,?,?,?)",
                    (_now(), file_name, md5, type_name, status, note))
        con.commit()
    finally:
        con.close()


def known_md5(db: Path) -> set[str]:
    if not Path(db).exists():
        return set()
    con = _con(db)
    try:
        return {r[0] for r in con.execute("SELECT md5 FROM uploads WHERE status = '已入库' AND md5 IS NOT NULL")}
    finally:
        con.close()


def list_uploads(db: Path) -> pd.DataFrame:
    if not Path(db).exists():
        return pd.DataFrame(columns=["uploaded_at", "file_name", "type_name", "status", "note"])
    con = _con(db)
    try:
        return pd.read_sql("SELECT uploaded_at, file_name, type_name, status, note FROM uploads ORDER BY id DESC", con)
    finally:
        con.close()


def _safe(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in s)


def save_report(db: Path, report_dir: Path, month: str, role: str, scope: str,
                internal: str, masked: str) -> tuple[int, bool]:
    """保存一份报告。返回 (版本号, 是否新版本)。内容没变时不新增版本。"""
    h = hashlib.md5(internal.encode("utf-8")).hexdigest()
    con = _con(db)
    try:
        row = con.execute("SELECT version, content_hash FROM reports WHERE month=? AND role=? AND scope=? "
                          "ORDER BY version DESC LIMIT 1", (month, role, scope)).fetchone()
        if row and row[1] == h:
            return row[0], False
        version = (row[0] + 1) if row else 1
        folder = Path(report_dir) / month
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{_safe(role)}_{_safe(scope)}_v{version}"
        p_int, p_mask = folder / f"{stem}.md", folder / f"{stem}_脱敏.md"
        p_int.write_text(internal, encoding="utf-8")
        p_mask.write_text(masked, encoding="utf-8")
        con.execute("INSERT INTO reports (month, role, scope, version, content_hash, generated_at, path_internal, "
                    "path_masked) VALUES (?,?,?,?,?,?,?,?)", (month, role, scope, version, h, _now(), str(p_int),
                                                             str(p_mask)))
        con.commit()
        return version, True
    finally:
        con.close()


def list_reports(db: Path) -> pd.DataFrame:
    if not Path(db).exists():
        return pd.DataFrame(columns=["id", "month", "role", "scope", "version", "generated_at"])
    con = _con(db)
    try:
        return pd.read_sql("SELECT id, month, role, scope, version, generated_at, path_internal, path_masked "
                           "FROM reports ORDER BY month DESC, role, scope, version DESC", con)
    finally:
        con.close()


def read_report(path: str) -> str:
    p = Path(path)
    return p.read_text(encoding="utf-8") if p.exists() else "（报告文件不存在，可能已被删除）"


# ---------------------------------------------------------------------------
# 清理（测试用）：删除报告版本、上传记录、网页上传的文件
# ---------------------------------------------------------------------------
def _remove_files(paths) -> None:
    for p in paths:
        try:
            Path(p).unlink()
        except FileNotFoundError:
            pass


def delete_report(db: Path, report_id: int) -> None:
    """删除某一个版本（内部版和脱敏版两个文件都删）。"""
    con = _con(db)
    try:
        row = con.execute("SELECT path_internal, path_masked FROM reports WHERE id = ?", (report_id,)).fetchone()
        if row:
            _remove_files(row)
            con.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            con.commit()
    finally:
        con.close()


def keep_latest_only(db: Path) -> int:
    """每份报告（月份 × 岗位 × 范围）只保留最新版本。返回删除的版本数。"""
    con = _con(db)
    try:
        old = con.execute("""SELECT id, path_internal, path_masked FROM reports r
                             WHERE version < (SELECT MAX(version) FROM reports x
                                              WHERE x.month = r.month AND x.role = r.role AND x.scope = r.scope)""").fetchall()
        for _, a, b in old:
            _remove_files([a, b])
        con.executemany("DELETE FROM reports WHERE id = ?", [(i,) for i, *_ in old])
        con.commit()
        return len(old)
    finally:
        con.close()


def clear_reports(db: Path, report_dir: Path) -> int:
    """清空全部历史报告。返回删除的版本数。"""
    con = _con(db)
    try:
        rows = con.execute("SELECT path_internal, path_masked FROM reports").fetchall()
        for a, b in rows:
            _remove_files([a, b])
        con.execute("DELETE FROM reports")
        con.commit()
    finally:
        con.close()
    for folder in sorted(Path(report_dir).glob("*"), reverse=True):   # 删掉空的月份文件夹
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    return len(rows)


def undo_web_uploads(db: Path, raw_dir: Path) -> int:
    """删除所有通过网页上传的文件（data/raw/uploads/），并清空上传记录。
    data/raw/ 里原本的数据文件不受影响。返回删除的文件数。调用后需要重新入库分析。"""
    import shutil
    folder = Path(raw_dir) / "uploads"
    n = len(list(folder.rglob("*.xlsx"))) if folder.exists() else 0
    if folder.exists():
        shutil.rmtree(folder)
    con = _con(db)
    try:
        con.execute("DELETE FROM uploads")
        con.commit()
    finally:
        con.close()
    return n
