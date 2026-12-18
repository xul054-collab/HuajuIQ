"""账号数据库：本机用 SQLite，云端网站用 PostgreSQL（例如 Neon）。

为什么需要云端数据库？
  Streamlit Community Cloud 这类免费服务器，重启或重新部署时会清空硬盘。账号和上传的数据如果只存在硬盘上，
  就会全部丢失。所以设置了 HUAJUIQ_STORE_URL 时：
    - 账号表 site.users 放在 PostgreSQL；
    - 每个账号的“数据包”（上传过的原始 Excel + 门店登记表）放在 site.packages；
    - 硬盘上的文件夹只当作“工作副本”：服务器重启后，用户登录时从数据包重新分析一遍即可恢复。
没设置 HUAJUIQ_STORE_URL 时（在自己电脑上运行），一切照旧：账号在 DATA_ROOT/accounts.db，数据在硬盘上。

这里只做最薄的一层封装：SQL 统一用 ? 占位符写，连 PostgreSQL 时自动换成 %s。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

import config

SCHEMA = "site"                       # 测试时会换成 site_test


def pg_ddl(schema: str) -> str:
    return PG_DDL.replace("{SCHEMA}", schema)


PG_DDL = """
CREATE SCHEMA IF NOT EXISTS {SCHEMA};
CREATE TABLE IF NOT EXISTS {SCHEMA}.users (
    user_id TEXT PRIMARY KEY, username TEXT NOT NULL, pw_hash TEXT NOT NULL, salt TEXT NOT NULL,
    created_at TEXT NOT NULL, fails INTEGER NOT NULL DEFAULT 0, locked_until DOUBLE PRECISION NOT NULL DEFAULT 0,
    rc_hash TEXT, rc_salt TEXT, last_login DOUBLE PRECISION);
CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower ON {SCHEMA}.users (lower(username));
CREATE TABLE IF NOT EXISTS {SCHEMA}.packages (
    user_id TEXT PRIMARY KEY REFERENCES {SCHEMA}.users(user_id) ON DELETE CASCADE,
    data BYTEA NOT NULL, size INTEGER NOT NULL, updated_at DOUBLE PRECISION NOT NULL);
"""


class DuplicateError(Exception):
    """违反唯一约束（例如用户名已存在）。"""


def cloud() -> bool:
    """是否使用云端数据库（设置了 HUAJUIQ_STORE_URL）。"""
    return bool(config.STORE_URL)


class DB:
    """SQLite / PostgreSQL 共用的小接口：execute、tx（事务）、close。"""

    def __init__(self, kind: str, con):
        self.kind, self.con = kind, con

    def execute(self, sql: str, params: tuple = ()):
        if self.kind == "pg":
            sql = sql.replace("?", "%s")
        try:
            return self.con.execute(sql, params)
        except Exception as e:                              # 两种数据库的“唯一约束”错误统一成 DuplicateError
            if isinstance(e, sqlite3.IntegrityError) or type(e).__name__ in ("UniqueViolation", "IntegrityError"):
                raise DuplicateError(str(e)) from None
            raise

    @contextmanager
    def tx(self):
        if self.kind == "pg":
            with self.con.transaction():
                yield self
        else:
            with self.con:
                yield self

    def close(self) -> None:
        self.con.close()


_pg_ready: set[tuple] = set()


def connect(root: Path | None = None) -> DB:
    """账号数据库连接。root 只用于本机 SQLite（测试时指定临时文件夹）。"""
    if cloud() and root is None:
        import psycopg                                      # 只有云端网站需要这个驱动
        con = psycopg.connect(config.STORE_URL, autocommit=True, connect_timeout=15)
        key = (config.STORE_URL, SCHEMA)
        if key not in _pg_ready:                            # 每个进程只建一次表
            con.execute(pg_ddl(SCHEMA))
            _pg_ready.add(key)
        con.execute(f"SET search_path TO {SCHEMA}")
        return DB("pg", con)
    root = Path(root or config.DATA_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(root / "accounts.db")
    con.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
        pw_hash TEXT NOT NULL, salt TEXT NOT NULL, created_at TEXT NOT NULL,
        fails INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0)""")
    cols = {r[1] for r in con.execute("PRAGMA table_info(users)")}
    for c, ty in (("rc_hash", "TEXT"), ("rc_salt", "TEXT"), ("last_login", "REAL")):   # 旧版本的账号表补字段
        if c not in cols:
            con.execute(f"ALTER TABLE users ADD COLUMN {c} {ty}")
            if c == "last_login":                           # 旧账号从现在开始计算 30 天
                import time
                con.execute("UPDATE users SET last_login = ?", (time.time(),))
                con.commit()
    return DB("sqlite", con)


# ---------------------------------------------------------------------------
# 数据包（只在云端保存；本机运行时数据本来就在硬盘上）
# ---------------------------------------------------------------------------
def save_package(user_id: str, data: bytes, now: float) -> bool:
    """保存 / 覆盖这个账号的数据包。超过上限返回 False（只保留在本次服务器运行期间）。"""
    if not cloud():
        return True
    if len(data) > config.STORE_PACKAGE_MAX_MB * 1024 * 1024:
        return False
    db = connect()
    try:
        db.execute("INSERT INTO packages (user_id, data, size, updated_at) VALUES (?, ?, ?, ?) "
                   "ON CONFLICT (user_id) DO UPDATE SET data = EXCLUDED.data, size = EXCLUDED.size, "
                   "updated_at = EXCLUDED.updated_at", (user_id, data, len(data), now))
    finally:
        db.close()
    return True


def load_package(user_id: str) -> bytes | None:
    if not cloud():
        return None
    db = connect()
    try:
        row = db.execute("SELECT data FROM packages WHERE user_id = ?", (user_id,)).fetchone()
    finally:
        db.close()
    return bytes(row[0]) if row else None


def delete_package(user_id: str) -> None:
    if not cloud():
        return
    db = connect()
    try:
        db.execute("DELETE FROM packages WHERE user_id = ?", (user_id,))
    finally:
        db.close()
