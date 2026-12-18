"""云端网站的账号与数据保存：30 天自动清理、服务器重启后从数据包恢复、PostgreSQL（Neon）实测。"""
import os
import time
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

import config
from src import accounts, guest, persist, store


def test_purge_inactive_deletes_account_and_data(tmp_path):
    now = time.time()
    old, _ = accounts.register("old_user", "abc12345", root=tmp_path)
    new, _ = accounts.register("new_user", "abc12345", root=tmp_path)
    accounts.login("new_user", "abc12345", root=tmp_path, now=now)
    con = store.connect(tmp_path)
    with con.tx():
        con.execute("UPDATE users SET last_login = ? WHERE user_id = ?", (now - 31 * 86400, old.user_id))
    con.close()
    (accounts.user_dir(old.user_id, tmp_path) / "x.txt").write_text("data")
    assert accounts.purge_inactive(30, root=tmp_path, now=now) == 1
    assert not accounts.user_dir(old.user_id, tmp_path).exists()
    with pytest.raises(accounts.AccountError):
        accounts.login("old_user", "abc12345", root=tmp_path)
    assert accounts.login("new_user", "abc12345", root=tmp_path).user_id == new.user_id
    assert accounts.purge_inactive(30, root=tmp_path, now=now) == 0


def test_login_refreshes_last_login(tmp_path):
    u, _ = accounts.register("someone", "abc12345", root=tmp_path)
    later = time.time() + 40 * 86400
    accounts.login("someone", "abc12345", root=tmp_path, now=later - 86400)   # 39 天后登录过一次
    assert accounts.purge_inactive(30, root=tmp_path, now=later) == 0


def test_old_sqlite_table_gets_last_login(tmp_path):
    import sqlite3
    con = sqlite3.connect(tmp_path / "accounts.db")
    con.execute("""CREATE TABLE users (user_id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
        pw_hash TEXT NOT NULL, salt TEXT NOT NULL, created_at TEXT NOT NULL,
        fails INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0)""")
    con.execute("INSERT INTO users (user_id, username, pw_hash, salt, created_at) VALUES ('a', 'x', 'h', 's', 't')")
    con.commit()
    con.close()
    db = store.connect(tmp_path)
    assert db.execute("SELECT last_login FROM users").fetchone()[0] > 0      # 旧账号从现在开始计时，不会被立刻删掉
    db.close()
    assert accounts.purge_inactive(30, root=tmp_path) == 0


def test_sync_saves_package_and_restores_after_restart(tmp_path, monkeypatch):
    """模拟云端：上传后存数据包；服务器重启（硬盘清空）后登录，自动从数据包恢复。"""
    cloud = {}
    monkeypatch.setattr(store, "cloud", lambda: True)
    monkeypatch.setattr(store, "save_package", lambda uid, data, now: cloud.__setitem__(uid, data) or True)
    monkeypatch.setattr(store, "load_package", lambda uid: cloud.get(uid))
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)

    def fake_restore(data, progress=None):        # 真正的恢复会重新分析 Excel；这里只把文件放回去
        excel, _ = guest.read_package(data)
        for name, content in excel:
            p = config.REAL_RAW_DIR / "uploads" / "r" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
        return {}
    monkeypatch.setattr(guest, "restore_package", fake_restore)

    def fake_st():
        return SimpleNamespace(session_state={}, spinner=lambda *a, **k: nullcontext(),
                               cache_data=SimpleNamespace(clear=lambda: None), error=lambda *a: None,
                               sidebar=SimpleNamespace(warning=lambda *a: None))

    user = accounts.User("a" * 32, "u", "t")
    d = user.data_dir
    try:
        config.use_session_dir(d)
        monkeypatch.setattr(persist, "st", fake_st())
        persist.sync(user)                                   # 第一次打开：云端没有数据，什么都不做
        assert cloud == {}
        f = d / "raw" / "uploads" / "x" / "销售.xlsx"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"PK-fake-excel")
        persist.sync(user)                                   # 上传后：存到云端
        assert user.user_id in cloud
        import shutil
        shutil.rmtree(d)                                     # 服务器重启：硬盘清空
        monkeypatch.setattr(persist, "st", fake_st())        # 新的浏览器会话
        persist.sync(user)
        assert guest.has_package_data(d)
        assert (d / "raw" / "uploads" / "r" / "销售.xlsx").read_bytes() == b"PK-fake-excel"
    finally:
        config.use_session_dir(None)


def test_sync_does_nothing_without_cloud(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "cloud", lambda: False)
    called = []
    monkeypatch.setattr(store, "load_package", lambda uid: called.append(uid))
    persist.sync(accounts.User("b" * 32, "u", "t"))
    assert called == []


@pytest.mark.skipif(not os.environ.get("HUAJUIQ_PG_TEST_URL"), reason="设置 HUAJUIQ_PG_TEST_URL 后才连真实数据库测试")
def test_postgres_accounts_and_packages(tmp_path, monkeypatch):
    """在真实 PostgreSQL（例如 Neon）上跑一遍：用独立的 site_test schema，测完删除。"""
    monkeypatch.setattr(config, "STORE_URL", os.environ["HUAJUIQ_PG_TEST_URL"])
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(store, "SCHEMA", "site_test")
    try:
        u, code = accounts.register("Cloud_User", "abc12345")
        with pytest.raises(accounts.AccountError, match="已经被注册"):
            accounts.register("cloud_user", "abc12345")             # 用户名不区分大小写
        assert accounts.login("CLOUD_USER", "abc12345").user_id == u.user_id
        new_code = accounts.reset_password("cloud_user", code, "xyz98765", "xyz98765")
        assert new_code != code and accounts.login("cloud_user", "xyz98765").user_id == u.user_id
        assert store.save_package(u.user_id, b"PK-pkg-1", time.time())
        assert store.save_package(u.user_id, b"PK-pkg-2", time.time())         # 覆盖
        assert store.load_package(u.user_id) == b"PK-pkg-2"
        assert accounts.purge_inactive(30, now=time.time() + 31 * 86400) == 1  # 31 天后：账号和数据包一起删除
        assert store.load_package(u.user_id) is None
        with pytest.raises(accounts.AccountError):
            accounts.login("cloud_user", "xyz98765")
    finally:
        import psycopg
        with psycopg.connect(os.environ["HUAJUIQ_PG_TEST_URL"], autocommit=True) as con:
            con.execute("DROP SCHEMA IF EXISTS site_test CASCADE")


def test_demo_data_built_once_when_sessions_start_together(tmp_path, monkeypatch):
    """网站刚上线时两个访客同时打开：演示数据只生成一次；中途失败不留“已完成”标记。"""
    import threading
    from src import demo_setup
    calls = []

    def slow_build(say):
        calls.append(1)
        time.sleep(0.3)
    monkeypatch.setattr(demo_setup, "READY_MARK", tmp_path / ".demo_ready")
    monkeypatch.setattr(demo_setup, "_build_demo", slow_build)
    ts = [threading.Thread(target=demo_setup.ensure_demo_data, args=(lambda *a: None,)) for _ in range(3)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert calls == [1] and demo_setup.demo_ready()

    monkeypatch.setattr(demo_setup, "READY_MARK", tmp_path / ".demo_ready2")
    monkeypatch.setattr(demo_setup, "_build_demo", lambda say: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        demo_setup.ensure_demo_data()
    assert not demo_setup.demo_ready()
