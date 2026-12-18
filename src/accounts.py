"""账号：注册、登录、每个账号自己的数据文件夹。（空白上传版网站使用）

- 账号保存在 DATA_ROOT/accounts.db（SQLite）；云端网站（设置了 HUAJUIQ_STORE_URL）保存在 PostgreSQL，
  见 src/store.py。密码不保存原文：用 scrypt 加随机盐做哈希，
  登录时重新计算再比较，所以就算数据库泄露也看不到密码。
- 每个账号的数据放在 DATA_ROOT/users/<随机 ID>/：上传的文件、数据库、报告、上传记录。
  文件夹名是随机 ID，不是用户名；不同账号之间互相看不到。
- 连续输错密码 5 次，锁定 10 分钟，防止被暴力猜密码。
- 找回密码用“恢复码”：注册时生成一串恢复码，只显示一次，由用户自己保存（同样只存哈希）。
  忘记密码时，用户名 + 恢复码即可重设密码；用过的恢复码立即作废，并生成新的恢复码。
  输错恢复码和输错密码共用同一个错误次数和锁定规则。
- 连续 RETENTION_DAYS 天（默认 30 天）没有登录的账号，连同数据自动删除（purge_inactive）。
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import shutil
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import config
from src import store

MAX_FAILS = 5
LOCK_SECONDS = 600
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]{3,20}$")
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"        # 去掉容易看错的 0/O、1/I


class AccountError(Exception):
    """给用户看的错误（中文说明）。"""


@dataclass
class User:
    user_id: str
    username: str
    created_at: str

    @property
    def data_dir(self) -> Path:
        return user_dir(self.user_id)


def _db(root: Path | None = None) -> store.DB:
    return store.connect(root)


def user_dir(user_id: str, root: Path | None = None) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", user_id):           # 防止拼出别的路径
        raise AccountError("账号 ID 不正确")
    return Path(root or config.DATA_ROOT) / "users" / user_id


def _hash(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()


def new_recovery_code() -> str:
    """16 位恢复码，分 4 组，例如 K7QF-2M9X-PA4T-HW8C（约 80 位随机性）。"""
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def _norm_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def _set_recovery_code(con: store.DB, user_id: str) -> str:
    code = new_recovery_code()
    salt = secrets.token_bytes(16)
    con.execute("UPDATE users SET rc_hash = ?, rc_salt = ? WHERE user_id = ?",
                (_hash(_norm_code(code), salt), salt.hex(), user_id))
    return code


def check_password_rules(password: str) -> None:
    if len(password) < 8:
        raise AccountError("密码至少 8 位")
    if len(password) > 128:
        raise AccountError("密码太长")
    if not (re.search(r"[A-Za-z]", password) and re.search(r"\d", password)):
        raise AccountError("密码需要同时包含字母和数字")


def register(username: str, password: str, password2: str | None = None, root: Path | None = None
             ) -> tuple[User, str]:
    """返回 (用户, 恢复码)。恢复码只在这里出现一次，界面要提醒用户保存。"""
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise AccountError("用户名 3–20 个字符，只能用中文、字母、数字和下划线")
    if password2 is not None and password != password2:
        raise AccountError("两次输入的密码不一致")
    check_password_rules(password)
    salt = secrets.token_bytes(16)
    u = User(uuid.uuid4().hex, username, time.strftime("%Y-%m-%d %H:%M:%S"))
    con = _db(root)
    try:
        if con.execute("SELECT 1 FROM users WHERE lower(username) = lower(?)", (username,)).fetchone():
            raise AccountError("这个用户名已经被注册了")
        with con.tx():
            con.execute("INSERT INTO users (user_id, username, pw_hash, salt, created_at, last_login) "
                        "VALUES (?,?,?,?,?,?)",
                        (u.user_id, username, _hash(password, salt), salt.hex(), u.created_at, time.time()))
            code = _set_recovery_code(con, u.user_id)
    except store.DuplicateError:
        raise AccountError("这个用户名已经被注册了") from None
    finally:
        con.close()
    user_dir(u.user_id, root).mkdir(parents=True, exist_ok=True)
    return u, code


def login(username: str, password: str, root: Path | None = None, now: float | None = None) -> User:
    now = now or time.time()
    con = _db(root)
    try:
        row = con.execute("SELECT user_id, username, pw_hash, salt, created_at, fails, locked_until "
                          "FROM users WHERE lower(username) = lower(?)", ((username or "").strip(),)).fetchone()
        if row is None:
            _hash(password or "", b"0" * 16)                    # 用户名不存在时也花同样时间，避免被试探
            raise AccountError("用户名或密码不正确")
        uid, name, pw_hash, salt, created, fails, locked_until = row
        if locked_until > now:
            raise AccountError(f"密码错误次数太多，请 {int((locked_until - now) // 60) + 1} 分钟后再试")
        if not hmac.compare_digest(_hash(password or "", bytes.fromhex(salt)), pw_hash):
            _record_fail(con, uid, fails, now)
            raise AccountError("用户名或密码不正确")
        with con.tx():
            con.execute("UPDATE users SET fails = 0, locked_until = 0, last_login = ? WHERE user_id = ?", (now, uid))
    finally:
        con.close()
    u = User(uid, name, created)
    user_dir(uid, root).mkdir(parents=True, exist_ok=True)
    return u


def _record_fail(con, uid: str, fails: int, now: float) -> None:
    fails += 1
    with con.tx():
        con.execute("UPDATE users SET fails = ?, locked_until = ? WHERE user_id = ?",
                    (0 if fails >= MAX_FAILS else fails, now + LOCK_SECONDS if fails >= MAX_FAILS else 0, uid))


def reset_password(username: str, code: str, new: str, new2: str, root: Path | None = None,
                   now: float | None = None) -> str:
    """忘记密码：用恢复码重设密码。成功后旧恢复码作废，返回新的恢复码。"""
    now = now or time.time()
    if new != new2:
        raise AccountError("两次输入的新密码不一致")
    check_password_rules(new)
    con = _db(root)
    try:
        row = con.execute("SELECT user_id, rc_hash, rc_salt, fails, locked_until FROM users WHERE lower(username) = lower(?)",
                          ((username or "").strip(),)).fetchone()
        if row is None or not row[1]:
            _hash(_norm_code(code), b"0" * 16)
            raise AccountError("用户名或恢复码不正确")
        uid, rc_hash, rc_salt, fails, locked_until = row
        if locked_until > now:
            raise AccountError(f"错误次数太多，请 {int((locked_until - now) // 60) + 1} 分钟后再试")
        if not hmac.compare_digest(_hash(_norm_code(code), bytes.fromhex(rc_salt)), rc_hash):
            _record_fail(con, uid, fails, now)
            raise AccountError("用户名或恢复码不正确")
        salt = secrets.token_bytes(16)
        with con.tx():
            con.execute("UPDATE users SET pw_hash = ?, salt = ?, fails = 0, locked_until = 0 WHERE user_id = ?",
                        (_hash(new, salt), salt.hex(), uid))
            return _set_recovery_code(con, uid)
    finally:
        con.close()


def regenerate_recovery_code(user: User, password: str, root: Path | None = None) -> str:
    """恢复码丢了：登录状态下输入密码，生成新的恢复码（旧的作废）。"""
    login(user.username, password, root)
    con = _db(root)
    try:
        with con.tx():
            return _set_recovery_code(con, user.user_id)
    finally:
        con.close()


def change_password(user: User, old: str, new: str, new2: str, root: Path | None = None) -> None:
    login(user.username, old, root)                              # 先验证旧密码
    if new != new2:
        raise AccountError("两次输入的新密码不一致")
    check_password_rules(new)
    salt = secrets.token_bytes(16)
    con = _db(root)
    try:
        with con.tx():
            con.execute("UPDATE users SET pw_hash = ?, salt = ? WHERE user_id = ?",
                        (_hash(new, salt), salt.hex(), user.user_id))
    finally:
        con.close()


def clear_data(user: User, root: Path | None = None) -> None:
    """删除这个账号上传的全部数据和报告，保留账号。"""
    d = user_dir(user.user_id, root)
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True, exist_ok=True)
    if root is None:
        store.delete_package(user.user_id)


def delete_account(user: User, password: str, root: Path | None = None) -> None:
    """注销账号：验证密码后，删除账号和全部数据。"""
    login(user.username, password, root)
    _delete(user.user_id, root)


def _delete(user_id: str, root: Path | None = None) -> None:
    """删除账号、硬盘上的数据和云端数据包。"""
    shutil.rmtree(user_dir(user_id, root), ignore_errors=True)
    con = _db(root)
    try:
        with con.tx():
            if con.kind == "pg":
                con.execute("DELETE FROM packages WHERE user_id = ?", (user_id,))
            con.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
    finally:
        con.close()


def purge_inactive(days: int | None = None, root: Path | None = None, now: float | None = None) -> int:
    """删除连续 days 天（默认 config.RETENTION_DAYS）没有登录的账号和它们的全部数据。返回删除个数。"""
    days = config.RETENTION_DAYS if days is None else days
    now = now or time.time()
    cutoff = now - days * 86400
    con = _db(root)
    try:
        ids = [r[0] for r in con.execute("SELECT user_id FROM users WHERE last_login IS NOT NULL AND last_login < ?",
                                         (cutoff,)).fetchall()]
    finally:
        con.close()
    for uid in ids:
        _delete(uid, root)
    return len(ids)
