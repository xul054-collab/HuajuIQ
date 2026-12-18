"""云端网站的数据保存与恢复（只在设置了 HUAJUIQ_STORE_URL 时工作）。

- 登录后第一次打开页面：如果服务器硬盘上没有这个账号的数据（服务器重启过），就从云端数据包恢复并重新分析。
- 之后每次页面运行：上传的原始文件有变化，就把新的数据包存回云端。
- 每 6 小时检查一次：连续 RETENTION_DAYS 天没登录的账号连同数据删除。
"""
from __future__ import annotations

import time

import config
from src import accounts, guest, store

st = None                                   # 第一次用到时再导入 streamlit（测试里可以换成假的）
PURGE_EVERY = 6 * 3600
_last_purge = 0.0


def _sig(data_dir) -> tuple:
    out = []
    for p, name in guest._package_files(data_dir):
        s = p.stat()
        out.append((name, s.st_size, s.st_mtime_ns))
    return tuple(out)


def maybe_purge(now: float | None = None) -> int:
    """每个服务器进程最多每 6 小时清理一次过期账号。"""
    global _last_purge
    if not store.cloud():
        return 0
    now = now or time.time()
    if now - _last_purge < PURGE_EVERY:
        return 0
    _last_purge = now
    try:
        return accounts.purge_inactive(now=now)
    except Exception:                        # 清理失败不影响网站使用，下次再试
        return 0


def sync(who) -> None:
    global st
    if not isinstance(who, accounts.User) or not store.cloud():
        return
    if st is None:
        import streamlit as st
    ss = st.session_state
    d = who.data_dir
    if not ss.get("_restored"):
        ss["_restored"] = True
        if not guest.has_package_data(d):
            pkg = store.load_package(who.user_id)
            if pkg:
                with st.spinner("正在恢复你上次上传的数据并重新分析（约 1 分钟）…"):
                    try:
                        guest.restore_package(pkg)
                    except Exception as e:     # 数据包坏了也不要让网站打不开
                        st.error(f"恢复数据失败：{e}。可以在左侧“数据包”里重新上传。")
                st.cache_data.clear()
        ss["_pkg_sig"] = _sig(d)
        return
    sig = _sig(d)
    if sig == ss.get("_pkg_sig"):
        return
    ss["_pkg_sig"] = sig
    if guest.has_package_data(d):
        if not store.save_package(who.user_id, guest.export_package(d), time.time()):
            st.sidebar.warning(f"数据超过 {config.STORE_PACKAGE_MAX_MB} MB，网站只能临时保存（服务器重启后会丢失）。"
                               "请在“数据包”里下载备份。")
