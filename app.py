"""HuajuIQ 看板入口：定义左侧菜单的页面和名称。

运行：python -m streamlit run app.py
"""
import streamlit as st

st.set_page_config(page_title="HuajuIQ 经营分析看板", layout="wide")

# 第一次运行（例如新电脑、公开网站）还没有模拟数据库时，自动生成
import config  # noqa: E402

if config.UPLOAD_ONLY:
    # 空白上传版：先登录（或进入访客模式）；之后所有数据读写都指向这个账号 / 访客自己的文件夹
    from src import persist
    from src.sessions import require_login, sidebar
    persist.maybe_purge()                       # 云端网站：清理连续 30 天没登录的账号
    who = require_login()
    config.use_session_dir(who.data_dir)
    persist.sync(who)                           # 云端网站：服务器重启后从数据库恢复数据；有新上传就存回去
    sidebar(who)
else:
    from src.demo_setup import demo_ready, ensure_demo_data, ensure_sim_data
    if config.DEMO_MODE and not demo_ready():
        with st.status("第一次启动，正在准备演示数据（约 1–2 分钟）…", expanded=True) as status:
            ensure_demo_data(status.write)        # 多个访客同时打开时只生成一次，其他人等待
            status.update(label="演示数据已准备好", state="complete")
    elif not config.DEMO_MODE and not config.DB_PATH.exists():
        with st.spinner("第一次启动，正在生成模拟数据（约 10 秒）…"):
            ensure_sim_data()

nav = st.navigation([
    st.Page("pages/0_经营概览.py", title="经营概览", default=True),
    st.Page("pages/1_门店分析.py", title="门店分析"),
    st.Page("pages/2_商品与品类.py", title="商品与品类"),
    st.Page("pages/4_预测与分类.py", title="预测与分类"),
    st.Page("pages/7_异常预警.py", title="异常预警"),
    st.Page("pages/8_AI助手.py", title="AI 助手"),
    st.Page("pages/9_SQL分析.py", title="SQL 分析"),
    st.Page("pages/3_对账与数据质量.py", title="对账与数据质量"),
    st.Page("pages/6_历史报告.py", title="历史报告"),
    st.Page("pages/5_数据管理.py", title="数据管理"),
])
nav.run()
if config.UPLOAD_ONLY:
    persist.sync(who)
