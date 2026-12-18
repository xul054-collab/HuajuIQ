"""上传、按内容识别、重叠以最新为准、历史报告与版本记忆。"""
import shutil
import sqlite3
import time

import pandas as pd
import pytest

from src import history
from src.real.build_real_db import build, latest_wins
from src.real.detect import detect_type
from src.reports import Ctx, Fmt, report_store
from src.dashboard_data import Masker
from src.uploads import process_uploads
from tests.real_fixtures import make_fake_raw


@pytest.fixture()
def env(tmp_path):
    make_fake_raw(tmp_path / "staging")
    raw = tmp_path / "raw"
    raw.mkdir()
    shutil.copy(tmp_path / "staging" / "direct_stores.csv", raw)
    kw = dict(raw_dir=raw, db_path=tmp_path / "r.db", processed_dir=tmp_path / "p", out_dir=tmp_path / "o",
              history_db=raw / "history.db", report_dir=tmp_path / "rep")
    return tmp_path, kw


def test_detect_by_content_not_filename(tmp_path):
    make_fake_raw(tmp_path)
    expect = {"销售明细2026-06-01_2026-06-30.xlsx": "pos", "会员消费商品明细2026-06-01_2026-06-30.xlsx": "member",
              "销货单明细表收入直营门店_加盟.xlsx": "erp_sales", "销售出库单明细表成本直营门店_加盟.xlsx": "erp_outbound",
              "直营门店经营报表.xlsx": "pnl", "2026.6月成本直营门店.xlsx": "inventory", "测试门店信息.xlsx": "store_info"}
    for i, (name, t) in enumerate(expect.items()):
        renamed = tmp_path / f"随便起的名字_{i}.xlsx"          # 改成毫无提示的文件名
        shutil.copy(tmp_path / name, renamed)
        assert detect_type(renamed)[0] == t, name
    bad = tmp_path / "坏文件.xlsx"
    bad.write_bytes(b"not an excel")
    assert detect_type(bad)[0] is None


def test_latest_wins_replaces_overlapping_periods():
    old = pd.DataFrame({"month": ["2026-05", "2026-06"], "v": [1, 2]})
    new = pd.DataFrame({"month": ["2026-06", "2026-07"], "v": [20, 30]})
    out, replaced = latest_wins([old, new], "month")
    assert out.set_index("month")["v"].to_dict() == {"2026-05": 1, "2026-06": 20, "2026-07": 30}
    assert replaced == 1


def test_upload_flow_dedup_and_memory(env):
    tmp, kw = env
    files = [(p.name, p.read_bytes()) for p in sorted((tmp / "staging").glob("*.xlsx"))]
    files.append(("不认识.xlsx", b"garbage"))
    r = process_uploads(files, **kw)
    status = {n: s for n, s, *_ in r["files"]}
    assert status["不认识.xlsx"] == "未识别"
    assert status["直营门店经营报表_1.xlsx"] == "重复文件"          # 和另一份经营报表内容相同
    assert r["built"] and r["reports_total"] > 0
    assert not list((kw["raw_dir"] / "uploads").rglob("不认识.xlsx"))  # 不认识的文件不保留
    r2 = process_uploads(files[:3], **kw)                             # 再传一次 → 全部是重复，不重建
    assert not r2["built"] and {s for _, s, *_ in r2["files"]} == {"重复文件"}
    log = history.list_uploads(kw["history_db"])
    assert len(log) == len(files) + 3                                  # 每次上传都有记录


def test_overlapping_pnl_upload_does_not_double_count(env):
    tmp, kw = env
    files = [(p.name, p.read_bytes()) for p in sorted((tmp / "staging").glob("*.xlsx"))]
    process_uploads(files, **kw)
    # 重新导出一份同月份的经营报表（内容略有不同 → 不是重复文件）
    import openpyxl
    wb = openpyxl.load_workbook(tmp / "staging" / "直营门店经营报表.xlsx")
    wb["6月"]["D3"] = 260                                           # 直营店1 收入从 250 改为 260
    newer = tmp / "经营报表重新导出.xlsx"
    wb.save(newer)
    time.sleep(0.05)
    process_uploads([(newer.name, newer.read_bytes())], **kw)
    con = sqlite3.connect(kw["db_path"])
    rev = con.execute("SELECT amount FROM store_pnl_monthly WHERE store_id='D01' AND line_item='主营业务收入'").fetchall()
    con.close()
    assert rev == [(260.0,)]                                         # 以新文件为准，没有变成 510


def test_report_versions_only_when_content_changes(env, tmp_path):
    _, kw = env
    db, rd = kw["history_db"], kw["report_dir"]
    v1 = history.save_report(db, rd, "2026-06", "财务", "全公司", "内容A", "脱敏A")
    v2 = history.save_report(db, rd, "2026-06", "财务", "全公司", "内容A", "脱敏A")
    v3 = history.save_report(db, rd, "2026-06", "财务", "全公司", "内容B", "脱敏B")
    assert v1 == (1, True) and v2 == (1, False) and v3 == (2, True)
    reps = history.list_reports(db)
    assert len(reps) == 2 and history.read_report(reps.iloc[0]["path_internal"]) == "内容B"


def test_store_report_masked_hides_scale(env):
    tmp, kw = env
    files = [(p.name, p.read_bytes()) for p in sorted((tmp / "staging").glob("*.xlsx"))]
    process_uploads(files, **kw)
    ctx = Ctx(kw["db_path"])
    internal = report_store(ctx, "2026-06", "D01", Fmt(Masker(False)))
    masked = report_store(ctx, "2026-06", "D01", Fmt(Masker(True, 362.0)))
    assert "¥262" in internal and "¥" not in masked                 # 脱敏版没有真实金额
    assert "（已隐藏）" in masked and "甲街" not in masked + internal   # 隐藏规模信息；只用门店代号
    assert "门店损益" in internal and "缺少" not in internal.split("\n")[3]


def test_cleanup_versions_and_undo_uploads(env):
    tmp, kw = env
    db, rd = kw["history_db"], kw["report_dir"]
    for content in ("A", "B", "C"):                                   # 同一份报告 3 个版本
        history.save_report(db, rd, "2026-06", "财务", "全公司", content, content)
    history.save_report(db, rd, "2026-06", "管理层", "全公司", "X", "X")
    assert history.keep_latest_only(db) == 2                          # 删掉 v1、v2
    reps = history.list_reports(db)
    assert sorted(reps["version"]) == [1, 3]
    history.delete_report(db, int(reps[reps["role"] == "管理层"]["id"].iloc[0]))
    assert len(history.list_reports(db)) == 1
    assert history.clear_reports(db, rd) == 1 and len(history.list_reports(db)) == 0
    assert not list(rd.rglob("*.md"))                                 # 文件也删掉了

    files = [(p.name, p.read_bytes()) for p in sorted((tmp / "staging").glob("*.xlsx"))]
    process_uploads(files, **kw)
    assert history.undo_web_uploads(db, kw["raw_dir"]) == 7          # 7 个被接收的文件
    assert not (kw["raw_dir"] / "uploads").exists() and len(history.list_uploads(db)) == 0
    assert (kw["raw_dir"] / "direct_stores.csv").exists()             # 原有文件不受影响
    r = process_uploads(files[:1], **kw)                              # 撤销后可以重新上传同一个文件
    assert r["files"][0][1] == "已接收"
    assert not r["built"] and "收银销售流水" in r["error"]              # 只有库存表、没有收银流水：友好提示，不崩溃


def test_finance_report_lists_every_store(env):
    """回归测试：合计行曾经可能覆盖掉某家门店（表格行号不连续时）。"""
    from src.reports import report_finance
    tmp, kw = env
    process_uploads([(p.name, p.read_bytes()) for p in sorted((tmp / "staging").glob("*.xlsx"))], **kw)
    ctx = Ctx(kw["db_path"])
    ctx.pnl = ctx.pnl.set_index(ctx.pnl.index + 1)              # 人为制造不连续的行号
    text = report_finance(ctx, "2026-06", Fmt(Masker(False)))
    table = text.split("## 一、直营门店损益")[1].split("##")[0]
    assert "直营店1" in table and "直营店2" in table and "合计" in table
