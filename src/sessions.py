"""空白上传版网站的入口页：登录 / 注册 / 找回密码 / 访客模式，以及侧边栏的账号和数据工具。

登录状态保存在浏览器会话里（st.session_state）：刷新页面或关闭浏览器后需要重新登录或重新进入访客模式。
- 账号：数据保存在服务器上这个账号的文件夹，重新登录后还在。
- 访客：临时空间（退出时清除，或 3 小时不用自动清除），或本电脑文件夹（只在自己电脑运行时可选）。
"""
from __future__ import annotations

import streamlit as st

import config
from src import accounts, guest


def current():
    """当前身份：accounts.User、guest.Guest，或 None（还没登录）。"""
    return st.session_state.get("user") or st.session_state.get("guest")


def _reset_state() -> None:
    for k in list(st.session_state.keys()):
        del st.session_state[k]
    st.cache_data.clear()


def _show_recovery_code() -> None:
    """注册或重设密码后，显示恢复码（只显示这一次），确认保存后才能继续。"""
    code, name = st.session_state["show_code"]
    st.title("请保存你的恢复码")
    st.warning("忘记密码时，需要用 **用户名 + 恢复码** 重设密码。恢复码**只显示这一次**，"
               "系统也只保存加密后的结果，无法再查看。请抄下来或下载保存。")
    st.code(code, language=None)
    st.download_button("⬇️ 下载恢复码（txt）", f"HuajuIQ 用户名：{name}\n恢复码：{code}\n".encode("utf-8"),
                       file_name="HuajuIQ_恢复码.txt", mime="text/plain")
    if st.checkbox("我已经保存好恢复码"):
        if st.button("继续", type="primary"):
            del st.session_state["show_code"]
            st.rerun()
    st.stop()


def require_login():
    """已登录（账号或访客）→ 返回身份；否则显示入口页并停止运行后面的页面。"""
    if "show_code" in st.session_state:
        _show_recovery_code()
    who = current()
    if who is not None:
        if isinstance(who, guest.Guest):
            guest.touch(who)
        return who

    st.title("HuajuIQ 连锁零售经营分析")
    st.markdown("上传门店系统导出的 Excel，自动生成经营看板、异常预警、销量预测和按岗位的月度报告。")
    t_login, t_reg, t_forgot, t_guest = st.tabs(["登录", "注册新账号", "忘记密码", "访客模式（不注册）"])
    with t_login:
        st.caption("登录后，你上传的数据和报告保存在你的账号下，下次登录还在。")
        if config.STORE_URL:
            st.caption(f"账号连续 {config.RETENTION_DAYS} 天没有登录，会连同上传的数据一起自动删除。")
        with st.form("login"):
            name = st.text_input("用户名")
            pw = st.text_input("密码", type="password")
            if st.form_submit_button("登录", type="primary"):
                try:
                    st.session_state["user"] = accounts.login(name, pw)
                    st.rerun()
                except accounts.AccountError as e:
                    st.error(str(e))
    with t_reg:
        with st.form("register"):
            name = st.text_input("用户名（3–20 个字符：中文、字母、数字、下划线）")
            pw = st.text_input("密码（至少 8 位，包含字母和数字）", type="password")
            pw2 = st.text_input("再输入一次密码", type="password")
            agree = st.checkbox("我知道：请不要上传含顾客姓名、手机号、员工工资等个人信息的文件。")
            if st.form_submit_button("注册", type="primary"):
                if not agree:
                    st.error("请先勾选确认")
                else:
                    try:
                        user, code = accounts.register(name, pw, pw2)
                        st.session_state["user"] = user
                        st.session_state["show_code"] = (code, user.username)
                        st.rerun()
                    except accounts.AccountError as e:
                        st.error(str(e))
        st.caption("注册成功后会给你一串恢复码，忘记密码时用它重设密码。")
        if config.STORE_URL:
            st.caption(f"上传的原始 Excel 会加密传输并保存在云端数据库，用于下次登录时恢复分析；"
                       f"连续 {config.RETENTION_DAYS} 天没有登录，账号和数据会自动删除，也可以随时在“账号设置”里删除。")
    with t_forgot:
        st.caption("用注册时保存的恢复码重设密码。重设成功后旧恢复码作废，会给你一串新的恢复码。")
        with st.form("forgot"):
            name = st.text_input("用户名")
            code = st.text_input("恢复码（例如 K7QF-2M9X-PA4T-HW8C）")
            new = st.text_input("新密码（至少 8 位，包含字母和数字）", type="password")
            new2 = st.text_input("再输入一次新密码", type="password")
            if st.form_submit_button("重设密码", type="primary"):
                try:
                    new_code = accounts.reset_password(name, code, new, new2)
                    st.session_state["user"] = accounts.login(name, new)
                    st.session_state["show_code"] = (new_code, st.session_state["user"].username)
                    st.rerun()
                except accounts.AccountError as e:
                    st.error(str(e))
        st.caption("恢复码也丢了的话，账号无法找回，只能重新注册。")
    with t_guest:
        st.markdown("不注册也可以使用。请选择数据保存在哪里：")
        options = ["临时空间（推荐体验时使用）"]
        if config.ALLOW_LOCAL_FOLDER:
            options.append("本电脑的文件夹")
        kind = st.radio("保存方式", options)
        if kind.startswith("临时"):
            st.info(f"**临时空间**：数据放在服务器的临时文件夹。点“退出访客模式”时立即清除；"
                    f"直接关掉网页的话，**{config.GUEST_TTL_HOURS} 小时**没有使用会自动清除。"
                    "想留着数据，可以在左侧“数据包”里下载到自己电脑，下次上传数据包即可恢复。")
            if st.button("以访客身份进入", type="primary"):
                st.session_state["guest"] = guest.start_temp()
                st.rerun()
        else:
            st.info(f"**本电脑的文件夹**：数据保存在你选的文件夹里的“{guest.FOLDER_NAME}”子文件夹，"
                    "退出后不会删除；下次进入访客模式时选择同一个文件夹，数据还在。")
            folder = st.text_input(r"文件夹完整路径（例如 C:\Users\你的用户名\Documents）")
            if st.button("使用这个文件夹进入", type="primary"):
                try:
                    st.session_state["guest"] = guest.start_folder(folder)
                    st.rerun()
                except guest.GuestError as e:
                    st.error(str(e))
        if not config.ALLOW_LOCAL_FOLDER:
            st.caption("说明：网站版不能直接写入你电脑上的文件夹，所以只提供临时空间 + 数据包下载。"
                       "在自己电脑上运行本系统时，可以选择保存到本电脑的文件夹。")
    st.caption("密码和恢复码只保存加密后的结果（scrypt 哈希），任何人都看不到原文。每个账号 / 访客的数据单独存放，互相看不到。")
    st.stop()


def _data_package_tools(data_dir) -> None:
    with st.sidebar.expander("📦 数据包（备份 / 恢复）"):
        st.caption("数据包包含你上传过的原始 Excel，可以下载到自己电脑保存；以后上传数据包即可恢复全部分析。")
        if guest.has_package_data(data_dir):
            st.download_button("⬇️ 下载数据包", guest.export_package(data_dir),
                               file_name="HuajuIQ_数据包.zip", mime="application/zip", key="dl_pkg")
        else:
            st.caption("还没有上传数据。")
        up = st.file_uploader("恢复数据包（zip）", type=["zip"], key=f"pkg_{st.session_state.get('pkg_round', 0)}")
        if up is not None and st.button("开始恢复", key="restore_pkg"):
            try:
                with st.spinner("正在恢复并重新分析…"):
                    res = guest.restore_package(up.getvalue())
                st.session_state["last_upload"] = res
                st.session_state["pkg_round"] = st.session_state.get("pkg_round", 0) + 1
                st.cache_data.clear()
                st.rerun()
            except guest.GuestError as e:
                st.error(str(e))


def sidebar(who) -> None:
    """侧边栏：身份、退出、账号设置 / 访客说明、数据包。"""
    if isinstance(who, guest.Guest):
        st.sidebar.markdown(f"🧳 **{who.label}**")
        if who.kind == "temp":
            st.sidebar.caption(f"退出时立即清除数据；关掉网页后 {config.GUEST_TTL_HOURS} 小时没有使用自动清除。"
                               "需要保留请先下载数据包。")
        else:
            st.sidebar.caption(f"数据保存在：{who.data_dir}")
        confirm = True
        if who.kind == "temp":
            confirm = st.sidebar.checkbox("我知道退出后临时数据会被删除", key="confirm_guest_exit")
        if st.sidebar.button("退出访客模式", key="guest_exit", disabled=not confirm):
            guest.end(who)
            _reset_state()
            st.rerun()
        _data_package_tools(who.data_dir)
        return

    user = who
    st.sidebar.markdown(f"👤 **{user.username}**")
    if st.sidebar.button("退出登录", key="logout"):
        _reset_state()
        st.rerun()
    _data_package_tools(user.data_dir)
    with st.sidebar.expander("账号设置"):
        with st.form("chpw"):
            st.markdown("**修改密码**")
            old = st.text_input("原密码", type="password")
            new = st.text_input("新密码", type="password")
            new2 = st.text_input("再输入一次新密码", type="password")
            if st.form_submit_button("修改"):
                try:
                    accounts.change_password(user, old, new, new2)
                    st.success("密码已修改")
                except accounts.AccountError as e:
                    st.error(str(e))
        with st.form("new_code"):
            st.markdown("**生成新的恢复码**（旧的作废）")
            pw = st.text_input("输入密码确认", type="password")
            if st.form_submit_button("生成"):
                try:
                    st.session_state["show_code"] = (accounts.regenerate_recovery_code(user, pw), user.username)
                    st.rerun()
                except accounts.AccountError as e:
                    st.error(str(e))
        st.markdown("**删除我上传的数据**（保留账号）")
        if st.checkbox("确认删除全部上传文件、数据库和报告", key="confirm_clear"):
            if st.button("删除数据", key="clear_data"):
                accounts.clear_data(user)
                for k in ("last_upload", "mode"):
                    st.session_state.pop(k, None)
                st.cache_data.clear()
                st.rerun()
        with st.form("delete_account"):
            st.markdown("**注销账号**（删除账号和全部数据，无法恢复）")
            pw = st.text_input("输入密码确认", type="password")
            if st.form_submit_button("注销账号"):
                try:
                    accounts.delete_account(user, pw)
                    _reset_state()
                    st.rerun()
                except accounts.AccountError as e:
                    st.error(str(e))
