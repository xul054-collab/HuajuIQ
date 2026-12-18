"""数据管理：系统识别到了哪些数据、因此能用哪些分析功能（有什么数据，就分析什么）。"""
import streamlit as st

from src import dashboard_data as D
from src import dashboard_ui as U

U.page_setup("数据管理")
mode, mk = U.sidebar()

ds, mods = U.cached("capability_report", mode)
st.caption("系统不要求一次提供所有数据：财务、门店、供应链三类数据，有哪类就开放哪些分析功能。")

c = st.columns(4)
for i, group in enumerate(["财务数据", "门店数据", "供应链数据"]):
    g = ds[ds["大类"] == group]
    have = int((g["记录数"] > 0).sum())
    c[i].metric(group, "✅ 已接入" if have else "❌ 未接入", f"{have} / {len(g)} 类数据", delta_color="off")
ready = int((mods["状态"] == "可用").sum())
c[3].metric("可用分析功能", f"{ready} / {len(mods)}")

st.subheader("已识别的数据")
show = ds.copy()
show["记录数"] = show["记录数"].map(lambda n: "—" if mk.enabled and n else f"{n:,}")
show["覆盖天数"] = show["覆盖天数"].map(lambda n: f"约 {n} 天" if n else "—")
st.dataframe(show.fillna("—"), hide_index=True)
if mk.enabled:
    st.caption("隐藏金额模式下不显示记录数（记录数也能反映经营规模）。")

st.subheader("分析功能")
m = mods.copy()
m["状态"] = m["状态"].map(U.STATUS_ICON)
st.dataframe(m, hide_index=True, height=490)

with st.expander("如何加入新的数据"):
    if mode == D.REAL:
        st.markdown(
            "1. 把公司系统导出的 Excel 放进项目的 `data\\raw\\` 文件夹（文件名规则见 `docs\\real_data_guide.md`）\n"
            "2. 在 PowerShell 运行 `python -m src.real.build_real_db`\n"
            "3. 刷新看板。新数据会自动出现在上面的清单里，满足条件的分析功能会变成“可用”。")
    else:
        st.markdown(f"模拟数据由 `python -m src.pipeline` 生成。切换到“{D.mode_label(D.REAL)}”可以查看企业数据的接入情况。")
