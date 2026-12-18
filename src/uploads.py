"""处理看板首页上传的文件：保存 → 识别类型 → 去重 → 入库分析 → 生成历史报告 → 记录到“记忆”。

上传的文件保存在 data/raw/uploads/<上传时间>/ 里（只在本地，不提交 Git）。
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

import config
from src import history
from src.real.detect import detect_type


def _md5_bytes(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()


def existing_md5(raw_dir: Path) -> set[str]:
    from src.real.loaders import file_md5
    return {file_md5(p) for p in Path(raw_dir).rglob("*.xlsx") if not p.name.startswith("~$")}


def process_uploads(files: list[tuple[str, bytes]], raw_dir: Path = config.REAL_RAW_DIR,
                    db_path: Path = config.REAL_DB_PATH, processed_dir: Path = config.REAL_PROCESSED_DIR,
                    out_dir: Path = config.REAL_OUTPUT_DIR, history_db: Path = config.REAL_HISTORY_DB,
                    report_dir: Path = config.REAL_REPORT_DIR, progress=None) -> dict:
    """files: [(文件名, 文件内容 bytes), …]。返回处理结果摘要。progress(文字) 用于在界面上显示进度。"""
    say = progress or (lambda msg: None)
    raw_dir = Path(raw_dir)
    folder = raw_dir / "uploads" / datetime.now().strftime("%Y%m%d_%H%M%S")
    have = existing_md5(raw_dir)
    rows, new_count = [], 0
    for name, data in files:
        md5 = _md5_bytes(data)
        if md5 in have:
            rows.append((name, "重复文件", "", "和已有文件内容完全相同，已跳过"))
            history.record_upload(history_db, name, md5, None, "重复文件", "内容与已有文件相同")
            continue
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / Path(name).name
        path.write_bytes(data)
        ftype, desc = detect_type(path)
        if ftype is None:
            path.unlink()                                   # 不认识的文件不保留
            rows.append((name, "未识别", "", desc))
            history.record_upload(history_db, name, md5, None, "未识别", desc)
            continue
        have.add(md5)
        new_count += 1
        rows.append((name, "已接收", desc, ""))
        history.record_upload(history_db, name, md5, desc, "已入库")
    if folder.exists() and not any(folder.iterdir()):
        folder.rmdir()

    result = {"files": rows, "new": new_count, "built": False}
    if new_count:
        from src.real.build_real_db import build
        from src.reports import generate_all
        say("正在读取和清洗数据（大文件第一次读取需要几十秒）…")
        try:
            r = build(raw_dir=raw_dir, db_path=db_path, processed_dir=processed_dir, out_dir=out_dir)
        except SystemExit as e:          # 例如还没有收银流水：文件已保存，等数据齐了再分析
            result["error"] = str(e).replace("[real] ", "") + " 已接收的文件会保留，补齐后会一起分析。"
            return result
        say("正在生成各岗位的月度报告…")
        rep = generate_all(db_path, history_db, report_dir)
        result.update(built=True, quality=r["quality"], skipped=r["skipped"],
                      reports_new=int((rep["结果"] == "新版本").sum()), reports_total=len(rep))
    return result
