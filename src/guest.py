"""访客模式（不注册）和“数据包”。

访客有两种保存方式：
1. 临时空间（网站上默认）：数据放在服务器的临时文件夹；点“退出访客模式”立即清除，
   直接关掉网页的话，超过 GUEST_TTL_HOURS 小时没有使用会自动清除。
   想留着数据，可以先“下载数据包”（zip）存到自己电脑，下次上传数据包即可恢复。
2. 本电脑的文件夹（只在自己电脑上运行时开放，ALLOW_LOCAL_FOLDER）：数据保存在选定文件夹里的
   “HuajuIQ数据”子文件夹，下次选择同一个文件夹，数据还在。
   发布到服务器时不开放：网站没有权限写访客电脑上的文件夹，而且让访客指定路径会让人往服务器上任意写文件。

数据包只包含上传过的原始 Excel、门店登记表和会员加密用的“盐”；恢复时重新识别、入库、生成报告，
不直接信任包里的数据库文件。
"""
from __future__ import annotations

import io
import shutil
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

import config

_last_sweep = 0.0
PACKAGE_MAX_MB = 300                     # 解压后总大小上限（防止“压缩炸弹”）
FOLDER_NAME = "HuajuIQ数据"


@dataclass
class Guest:
    kind: str                            # "temp" 或 "folder"
    data_dir: Path

    @property
    def label(self) -> str:
        return "访客（临时空间）" if self.kind == "temp" else "访客（本电脑文件夹）"


# ---------------------------------------------------------------------------
# 临时空间
# ---------------------------------------------------------------------------
def sweep(root: Path | None = None, ttl_hours: float | None = None, now: float | None = None) -> int:
    """删除超过保留时间没有使用的临时空间，返回删除个数。"""
    root = Path(root or config.GUEST_ROOT)
    ttl = (ttl_hours if ttl_hours is not None else config.GUEST_TTL_HOURS) * 3600
    now = now or time.time()
    n = 0
    if not root.exists():
        return 0
    for d in root.iterdir():
        if d.is_dir():
            last = max([d.stat().st_mtime] + [p.stat().st_mtime for p in d.rglob("*")])
            if now - last > ttl:
                shutil.rmtree(d, ignore_errors=True)
                n += 1
    return n


def start_temp(root: Path | None = None) -> Guest:
    global _last_sweep
    root = Path(root or config.GUEST_ROOT)
    if time.time() - _last_sweep > 600:                     # 最多 10 分钟清理一次
        _last_sweep = time.time()
        sweep(root)
    d = root / uuid.uuid4().hex
    d.mkdir(parents=True, exist_ok=True)
    return Guest("temp", d)


def touch(g: Guest) -> None:
    """每次打开页面更新“最后使用时间”，正在用的空间不会被清除。"""
    if g.kind == "temp" and g.data_dir.exists():
        g.data_dir.touch()


def end(g: Guest) -> None:
    """退出访客模式：临时空间立即删除；本电脑文件夹保留。"""
    if g.kind == "temp":
        shutil.rmtree(g.data_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 本电脑文件夹
# ---------------------------------------------------------------------------
class GuestError(Exception):
    pass


def start_folder(folder: str) -> Guest:
    if not config.ALLOW_LOCAL_FOLDER:
        raise GuestError("网站版不能保存到你电脑上的文件夹，请使用临时空间，并用“下载数据包”保存到本地。")
    p = Path((folder or "").strip().strip('"'))
    if not str(p) or not p.is_absolute():
        raise GuestError(r"请填写完整的文件夹路径，例如 C:\Users\你的用户名\Documents")
    if not p.is_dir():
        raise GuestError("这个文件夹不存在，请先在电脑上建好，或者换一个文件夹")
    d = p / FOLDER_NAME
    try:
        d.mkdir(exist_ok=True)
        probe = d / ".write_test"
        probe.write_text("ok")
        probe.unlink()
    except OSError:
        raise GuestError("这个文件夹没有写入权限，请换一个") from None
    return Guest("folder", d)


# ---------------------------------------------------------------------------
# 数据包：下载 / 恢复
# ---------------------------------------------------------------------------
def _package_files(data_dir: Path) -> list[tuple[Path, str]]:
    raw = Path(data_dir) / "raw"
    out = []
    if raw.exists():
        for p in sorted(raw.rglob("*")):
            if p.is_file() and (p.suffix.lower() == ".xlsx" or p.name in ("direct_stores.csv", ".member_salt")):
                out.append((p, p.relative_to(raw).as_posix()))
    return out


def has_package_data(data_dir: Path) -> bool:
    return any(p.suffix.lower() == ".xlsx" for p, _ in _package_files(data_dir))


def export_package(data_dir: Path) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("说明.txt", "HuajuIQ 数据包：包含上传过的原始 Excel。在 HuajuIQ 网站上选择“恢复数据包”即可重新分析。\n")
        for p, name in _package_files(data_dir):
            z.write(p, "raw/" + name)
    return buf.getvalue()


def read_package(data: bytes) -> tuple[list[tuple[str, bytes]], dict[str, bytes]]:
    """检查并读取数据包：返回 ([(Excel 文件名, 内容)], {登记表/盐: 内容})。不合格的包直接报错。"""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise GuestError("这不是 HuajuIQ 数据包（zip 文件无法打开）") from None
    total = sum(i.file_size for i in z.infolist())
    if total > PACKAGE_MAX_MB * 1024 * 1024:
        raise GuestError(f"数据包解压后超过 {PACKAGE_MAX_MB} MB，无法恢复")
    excel, extra = [], {}
    for i in z.infolist():
        name = i.filename
        if i.is_dir() or name == "说明.txt":
            continue
        if not name.startswith("raw/") or ".." in name or name.startswith("/") or "\\" in name:
            raise GuestError(f"数据包里有不认识的文件：{name}")
        base = name.rsplit("/", 1)[-1]
        if base in ("direct_stores.csv", ".member_salt"):
            extra[base] = z.read(i)
        elif base.lower().endswith(".xlsx"):
            excel.append((base, z.read(i)))
        else:
            raise GuestError(f"数据包里有不认识的文件：{name}")
    if not excel:
        raise GuestError("数据包里没有 Excel 文件")
    return excel, extra


def restore_package(data: bytes, progress=None) -> dict:
    """把数据包恢复到当前空间（config 里的路径已经指向当前账号 / 访客的文件夹），并重新分析。"""
    from src.uploads import process_uploads
    excel, extra = read_package(data)
    raw = Path(config.REAL_RAW_DIR)
    raw.mkdir(parents=True, exist_ok=True)
    for name, content in extra.items():
        target = raw / name
        if not target.exists():                    # 已有的登记表和盐不覆盖，保证代号、会员加密前后一致
            target.write_bytes(content)
    return process_uploads(excel, progress=progress)
