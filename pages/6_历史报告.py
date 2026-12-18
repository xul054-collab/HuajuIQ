"""历史报告：按岗位、门店、月份查看存档的月度报告，以及跨月对比。"""
import pandas as pd
import streamlit as st

import config
from src import dashboard_data as D
from src import dashboard_ui as U
from src import history

U.page_setup("历史报告")
mode, mk = U.sidebar()

if not config.REAL_DB_PATH.exists():
    st.info("还没有真实数据。请先在“经营概览”页上传公司数据。")
    st.stop()
if mode == D.SIM:
    st.info(f"历史报告基于企业数据按月生成，请在左侧把数据来源切换到“{D.mode_label(D.REAL)}”。")
    st.stop()

reps = history.list_reports(config.REAL_HISTORY_DB)
c1, c2 = st.columns([4, 1])
c1.caption("每个月按岗位自动生成报告：管理层、店长（每家直营店一份）、财务、采购与供应链。"
           "数据更新后会自动生成新版本，旧版本保留可查。报告只写有数据支撑的内容。")
if c2.button("重新生成报告", help="根据当前数据库重新生成；内容没变的报告不会新增版本"):
    from src.reports import generate_all
    with st.spinner("正在生成…"):
        res = generate_all()
    st.toast(f"完成：新版本 {int((res['结果'] == '新版本').sum())} 份，无变化 {int((res['结果'] == '无变化').sum())} 份")
    st.rerun()
if not len(reps):
    st.warning("还没有历史报告。点右上角“重新生成报告”，根据现有数据生成。")
    st.stop()

left, right = st.columns([1, 3])
with left:
    role = st.radio("岗位", ["管理层", "店长", "财务", "采购与供应链"])
    sub = reps[reps["role"] == role]
    scope = "全公司"
    if role == "店长":
        scope = st.selectbox("门店", sorted(sub["scope"].unique()))
        sub = sub[sub["scope"] == scope]
    months = sorted(sub["month"].unique(), reverse=True)
    month = st.selectbox("月份", months)
    vers = sub[sub["month"] == month].sort_values("version", ascending=False)
    labels = [f"v{r.version}（{r.generated_at}）" for r in vers.itertuples()]
    pick = st.selectbox("版本", labels, help="数据更新后报告内容有变化，就会产生新版本")
    row = vers.iloc[labels.index(pick)]
    st.caption(f"该岗位共存档 {sub['month'].nunique()} 个月、{len(sub)} 个版本")

with right:
    text = history.read_report(row["path_masked"] if mk.enabled else row["path_internal"])
    st.download_button("下载这份报告（Markdown）", text.encode("utf-8"),
                       file_name=f"{role}_{scope}_{month}_v{row['version']}{'_脱敏' if mk.enabled else ''}.md",
                       mime="text/markdown")
    with st.container(border=True):
        st.markdown(text)

st.divider()
if role == "店长":
    st.subheader(f"{scope} 跨月对比")
    h = U.real("real_store_history")
    h = h[h["store"] == scope]
elif role in ("管理层", "财务"):
    st.subheader("直营门店跨月对比")
    h = U.real("real_store_history")
else:
    h = pd.DataFrame()
if len(h):
    h = mk.apply(h, ["sales", "revenue", "operating_profit"])
    if mk.enabled:
        h = h.drop(columns=["avg_ticket"])
    fig = U.line(h, "month", "sales", color="store", cmap=U.color_map(h["store"]), markers=True, y_title=mk.unit)
    st.plotly_chart(fig)
    U.table(h.rename(columns={"sales": "收银销售额", "sales_mom": "销售环比", "avg_ticket": "客单价",
                              "takeaway_share": "外卖占比"}), mk)

# ---------------------------------------------------------------------------
st.divider()
with st.expander("🧹 清理记忆（测试用）"):
    st.caption("以下操作会删除数据，每个操作都需要先勾选确认。data\\raw 里原本的数据文件不会被删除。")
    a, b = st.columns(2)
    with a:
        st.markdown(f"**删除当前查看的版本**（{role} · {scope} · {month} · v{row['version']}）")
        ok1 = st.checkbox("我确认删除这一个版本", key="ok1")
        if st.button("删除这个版本", disabled=not ok1):
            history.delete_report(config.REAL_HISTORY_DB, int(row["id"]))
            st.toast("已删除")
            st.rerun()

        st.markdown("**只保留每份报告的最新版本**")
        ok2 = st.checkbox("我确认删除所有旧版本", key="ok2")
        if st.button("删除旧版本", disabled=not ok2):
            n = history.keep_latest_only(config.REAL_HISTORY_DB)
            st.toast(f"已删除 {n} 个旧版本")
            st.rerun()
    with b:
        st.markdown("**清空全部历史报告**（之后点“重新生成报告”，版本从 v1 重新开始）")
        ok3 = st.checkbox("我确认清空全部历史报告", key="ok3")
        if st.button("清空历史报告", disabled=not ok3):
            n = history.clear_reports(config.REAL_HISTORY_DB, config.REAL_REPORT_DIR)
            st.toast(f"已删除 {n} 个报告版本")
            st.rerun()

        st.markdown("**撤销网页上传的文件**（删除 data\\raw\\uploads 里的文件、清空上传记录，数据恢复到上传前，"
                    "历史报告也一并清空后重新生成）")
        ok4 = st.checkbox("我确认撤销所有网页上传", key="ok4")
        if st.button("撤销上传并重新分析", disabled=not ok4):
            from src.real.build_real_db import build
            from src.reports import generate_all
            with st.spinner("正在恢复数据并重新生成报告…"):
                n = history.undo_web_uploads(config.REAL_HISTORY_DB, config.REAL_RAW_DIR)
                build()
                history.clear_reports(config.REAL_HISTORY_DB, config.REAL_REPORT_DIR)
                generate_all()
            st.cache_data.clear()
            st.session_state.pop("last_upload", None)
            st.toast(f"已删除 {n} 个上传文件，数据已恢复")
            st.rerun()
