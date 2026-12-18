"""空白上传版：账号注册登录、账号之间数据隔离、没有登记表时自动识别直营店、只有部分数据时也能分析。"""
import pytest

import config
from src import dashboard_data as D
from src import accounts
from src.real import stores as S
from src.real.build_real_db import build
from tests.real_fixtures import make_fake_raw


def test_paths_follow_the_session(tmp_path):
    default = str(config.REAL_DB_PATH)
    try:
        config.use_session_dir(tmp_path / "a")
        assert str(config.REAL_DB_PATH) == str(tmp_path / "a" / "real.db")
        assert config.REAL_RAW_DIR / "x.xlsx" == tmp_path / "a" / "raw" / "x.xlsx"
        assert str(config.REAL_HISTORY_DB).startswith(str(tmp_path / "a"))
        config.use_session_dir(tmp_path / "b")
        assert str(config.REAL_DB_PATH) == str(tmp_path / "b" / "real.db")
    finally:
        config.use_session_dir(None)
    assert str(config.REAL_DB_PATH) == default


def test_register_login_and_password_storage(tmp_path):
    u, code = accounts.register("小明_01", "abc12345", "abc12345", root=tmp_path)
    assert accounts.user_dir(u.user_id, tmp_path).exists()
    assert accounts.login("小明_01", "abc12345", root=tmp_path).user_id == u.user_id
    assert accounts.login("小明_01".upper(), "abc12345", root=tmp_path).user_id == u.user_id   # 用户名不区分大小写
    raw = (tmp_path / "accounts.db").read_bytes()
    assert b"abc12345" not in raw and code.replace("-", "").encode() not in raw   # 密码、恢复码都不保存原文
    for bad in [("小明_01", "abc12345"), ("ab", "abc12345"), ("新用户", "short1"), ("新用户", "onlyletters")]:
        with pytest.raises(accounts.AccountError):
            accounts.register(*bad, root=tmp_path)
    with pytest.raises(accounts.AccountError, match="不一致"):
        accounts.register("新用户", "abc12345", "abc12346", root=tmp_path)
    with pytest.raises(accounts.AccountError, match="不正确"):
        accounts.login("小明_01", "wrong123", root=tmp_path)
    with pytest.raises(accounts.AccountError, match="不正确"):
        accounts.login("没有这个人", "abc12345", root=tmp_path)


def test_password_reset_with_recovery_code(tmp_path):
    u, code = accounts.register("forgetful", "abc12345", root=tmp_path)
    assert len(code) == 19 and code.count("-") == 3
    with pytest.raises(accounts.AccountError, match="恢复码不正确"):
        accounts.reset_password("forgetful", "AAAA-BBBB-CCCC-DDDD", "newpass11", "newpass11", root=tmp_path)
    new_code = accounts.reset_password("forgetful", code.lower().replace("-", " "), "newpass11", "newpass11",
                                       root=tmp_path)                       # 大小写、分隔符不影响
    assert accounts.login("forgetful", "newpass11", root=tmp_path)
    with pytest.raises(accounts.AccountError):
        accounts.login("forgetful", "abc12345", root=tmp_path)              # 旧密码失效
    with pytest.raises(accounts.AccountError):                               # 用过的恢复码作废
        accounts.reset_password("forgetful", code, "again123", "again123", root=tmp_path)
    assert new_code != code
    code3 = accounts.regenerate_recovery_code(u, "newpass11", root=tmp_path)
    assert accounts.reset_password("forgetful", code3, "third123", "third123", root=tmp_path)


def test_recovery_code_guess_is_locked(tmp_path):
    accounts.register("guessme", "abc12345", root=tmp_path)
    t = 2_000_000.0
    for _ in range(accounts.MAX_FAILS):
        with pytest.raises(accounts.AccountError):
            accounts.reset_password("guessme", "AAAA-AAAA-AAAA-AAAA", "x1234567", "x1234567", root=tmp_path, now=t)
    with pytest.raises(accounts.AccountError, match="分钟后再试"):
        accounts.login("guessme", "abc12345", root=tmp_path, now=t + 1)


def test_guest_temp_space_and_sweep(tmp_path):
    from src import guest
    g1, g2 = guest.start_temp(root=tmp_path), guest.start_temp(root=tmp_path)
    assert g1.data_dir != g2.data_dir and g1.kind == "temp"
    (g1.data_dir / "f.txt").write_text("x")
    import os
    import time
    old = time.time() - (config.GUEST_TTL_HOURS + 1) * 3600
    for p in (g1.data_dir / "f.txt", g1.data_dir):
        os.utime(p, (old, old))
    assert guest.sweep(tmp_path) == 1 and not g1.data_dir.exists() and g2.data_dir.exists()
    guest.end(g2)
    assert not g2.data_dir.exists()                                         # 退出时立即清除


def test_guest_local_folder_only_when_allowed(tmp_path, monkeypatch):
    from src import guest
    monkeypatch.setattr(config, "ALLOW_LOCAL_FOLDER", False)
    with pytest.raises(guest.GuestError, match="网站版"):
        guest.start_folder(str(tmp_path))
    monkeypatch.setattr(config, "ALLOW_LOCAL_FOLDER", True)
    for bad in ("", "relative/path", str(tmp_path / "missing")):
        with pytest.raises(guest.GuestError):
            guest.start_folder(bad)
    g = guest.start_folder(str(tmp_path))
    assert g.data_dir == tmp_path / guest.FOLDER_NAME and g.data_dir.exists()
    guest.end(g)
    assert g.data_dir.exists()                                              # 本电脑文件夹：退出不删除


def test_data_package_roundtrip_and_validation(tmp_path):
    import io
    import zipfile
    from src import guest
    src = tmp_path / "a"
    (src / "raw" / "uploads" / "x").mkdir(parents=True)
    (src / "raw" / "uploads" / "x" / "销售.xlsx").write_bytes(b"PK-fake-excel")
    (src / "raw" / "direct_stores.csv").write_text("store_id,alias,keywords\n", encoding="utf-8")
    (src / "raw" / "history.db").write_bytes(b"not exported")
    data = guest.export_package(src)
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert "raw/uploads/x/销售.xlsx" in names and "raw/direct_stores.csv" in names
    assert not any("history.db" in n for n in names)
    excel, extra = guest.read_package(data)
    assert excel == [("销售.xlsx", b"PK-fake-excel")] and "direct_stores.csv" in extra

    def bad_zip(name):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(name, b"x")
        return buf.getvalue()
    for name in ("../evil.xlsx", "raw/../../evil.xlsx", "raw/run.exe", "other/a.xlsx"):
        with pytest.raises(guest.GuestError):
            guest.read_package(bad_zip(name))
    with pytest.raises(guest.GuestError):
        guest.read_package(b"not a zip")


def test_lockout_after_repeated_failures(tmp_path):
    accounts.register("lock_me", "abc12345", root=tmp_path)
    t = 1_000_000.0
    for _ in range(accounts.MAX_FAILS):
        with pytest.raises(accounts.AccountError):
            accounts.login("lock_me", "wrong123", root=tmp_path, now=t)
    with pytest.raises(accounts.AccountError, match="分钟后再试"):
        accounts.login("lock_me", "abc12345", root=tmp_path, now=t + 1)        # 锁定期间密码对也不行
    assert accounts.login("lock_me", "abc12345", root=tmp_path, now=t + accounts.LOCK_SECONDS + 1)


def test_accounts_are_isolated_and_deletable(tmp_path):
    a, _ = accounts.register("user_a", "abc12345", root=tmp_path)
    b, _ = accounts.register("user_b", "abc12345", root=tmp_path)
    da, db = accounts.user_dir(a.user_id, tmp_path), accounts.user_dir(b.user_id, tmp_path)
    assert da != db and a.username not in str(da)                           # 文件夹名是随机 ID
    try:
        config.use_session_dir(da)
        (config.REAL_RAW_DIR).mkdir(parents=True, exist_ok=True)
        (config.REAL_RAW_DIR / "a.xlsx").write_text("x")
        config.use_session_dir(db)
        assert not (config.REAL_RAW_DIR / "a.xlsx").exists()                 # B 看不到 A 的文件
    finally:
        config.use_session_dir(None)
    accounts.change_password(a, "abc12345", "newpass99", "newpass99", root=tmp_path)
    assert accounts.login("user_a", "newpass99", root=tmp_path)
    accounts.clear_data(a, root=tmp_path)
    assert da.exists() and not any(da.iterdir())
    with pytest.raises(accounts.AccountError):
        accounts.delete_account(b, "wrong123", root=tmp_path)
    accounts.delete_account(b, "abc12345", root=tmp_path)
    assert not db.exists()
    with pytest.raises(accounts.AccountError):
        accounts.login("user_b", "abc12345", root=tmp_path)
    with pytest.raises(accounts.AccountError):
        accounts.user_dir("../../etc", tmp_path)


def test_infer_registry():
    rows = S.infer_registry(["类别", "", "总计", "[001]东湖路店", "[002]西山路店", "备注"], [])
    assert rows == [("D01", "直营店1", "东湖路"), ("D02", "直营店2", "西山路")]
    rows = S.infer_registry([], ["品牌（演示市东湖路店）", "品牌（演示市西山路店）"])
    assert [r[1] for r in rows] == ["直营店1", "直营店2"]


@pytest.fixture(scope="module")
def pos_only_db(tmp_path_factory):
    base = tmp_path_factory.mktemp("pos_only")
    make_fake_raw(base / "full")
    raw = base / "raw"
    raw.mkdir()
    from src.real.detect import detect_type
    for p in (base / "full").rglob("*.xlsx"):
        if detect_type(p)[0] == "pos":
            (raw / p.name).write_bytes(p.read_bytes())
    build(raw_dir=raw, db_path=base / "real.db", processed_dir=base / "p", out_dir=base / "o")
    return base


def test_pos_only_upload_builds_and_infers_stores(pos_only_db):
    assert (pos_only_db / "raw" / "direct_stores.csv").exists()          # 自动生成登记表
    stores = D._read(pos_only_db / "real.db", "SELECT * FROM stores")
    assert len(stores) and (stores["store_type"] == "直营").all()        # 没有经营报表：全部按直营店
    assert stores["alias"].str.match(r"直营店\d+$").all()                  # 只显示代号


def test_pos_only_assistant_and_queries(pos_only_db):
    from tests.test_agent import loader
    from src.agent.router import answer
    from src.agent.tools import Toolbox
    db = pos_only_db / "real.db"
    assert len(D.real_direct_pnl(db)) == 0 and len(D.real_store_history(db))
    tb = Toolbox(D.REAL, D.Masker(False), loader(D.REAL, db))
    for q in ["最近经营情况怎么样", "哪家店卖得最好", "有哪些数据", "最近有什么异常"]:
        assert answer(q, tb).text                                          # 不报错，给出回答


def test_upload_only_hides_sim_and_gpt(monkeypatch, full_db, tmp_path):
    monkeypatch.setattr(config, "UPLOAD_ONLY", True)
    assert D.available_modes(sim_db=full_db["db"], real_db=tmp_path / "none.db") == []
    assert D.mode_label(D.REAL) == "我上传的数据"
    from src.agent import llm
    assert llm.availability(D.REAL, llm.Settings("k", "m", 5, True))[0] is False


@pytest.mark.parametrize("extra", ["pnl", "inventory", "member", "erp_sales", "erp_outbound", "store_info"])
def test_any_partial_upload_builds(tmp_path_factory, extra):
    """访客可能只上传收银流水 + 任意一种其他数据：都不能让分析失败。"""
    from src.real.detect import detect_type
    from src.reports import generate_all
    base = tmp_path_factory.mktemp(f"partial_{extra}")
    make_fake_raw(base / "full")
    raw = base / "raw"
    raw.mkdir()
    for p in (base / "full").rglob("*.xlsx"):
        if detect_type(p)[0] in ("pos", extra):
            (raw / p.name).write_bytes(p.read_bytes())
    try:
        config.use_session_dir(base)
        build(raw_dir=raw, db_path=base / "real.db", processed_dir=base / "processed", out_dir=base / "out")
        generate_all()
    finally:
        config.use_session_dir(None)
    assert len(D._read(base / "real.db", "SELECT * FROM pos_sales"))
