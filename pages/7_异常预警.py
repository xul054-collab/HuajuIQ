"""异常预警：统计规则 + Isolation Forest，每条预警都有证据和待核查事项。"""
import pandas as pd
import streamlit as st

from src import anomaly
from src import dashboard_data as D
from src import dashboard_ui as U

U.page_setup("异常预警")
mode, mk = U.sidebar()

al = U.cached("alerts", mode)
st.caption("先用可解释的统计规则（与本店历史比较、与其他门店同期比较），再用 Isolation Forest 找多指标组合的异常。"
           + anomaly.NOTE)
if not len(al):
    st.success("没有触发任何预警规则。")
    st.stop()

c = st.columns(4)
c[0].metric("预警总数", f"{len(al)} 条")
for i, sev in enumerate(["高", "中", "低"], start=1):
    c[i].metric(U.SEVERITY_ICON[sev], f"{int((al['severity'] == sev).sum())} 条")

f1, f2, f3 = st.columns([2, 3, 2])
sevs = f1.multiselect("严重程度", ["高", "中", "低"], default=["高", "中"])
types = f2.multiselect("预警类型", sorted(al["type"].unique()), default=sorted(al["type"].unique()))
stores = ["全部"] + sorted(al["store"].dropna().unique())
store = f3.selectbox("门店", stores)
view = al[al["severity"].isin(sevs) & al["type"].isin(types)]
if store != "全部":
    view = view[view["store"] == store]

left, right = st.columns([2, 3])
with left:
    by_type = view.groupby("type").size().sort_values().reset_index(name="条数")
    if len(by_type):
        fig = U.bar(by_type, "条数", "type", orientation="h", height=320)
        fig.update_yaxes(title=None)
        fig.update_xaxes(title="条数")
        st.plotly_chart(fig)
with right:
    if len(view):
        m = view.assign(month=view["start"].str[:7]).groupby(["month", "severity"]).size().reset_index(name="条数")
        st.plotly_chart(U.bar(m, "month", "条数", color="severity", barmode="stack", height=320,
                              cmap={"高": U.SERIES[7], "中": U.SERIES[1], "低": U.SERIES[3]}))

show = U.mask_alerts(view, mk)
show = show.assign(期间=show["start"] + " ~ " + show["end"], 严重程度=show["severity"].map(U.SEVERITY_ICON))
st.dataframe(show[["期间", "store", "object", "type", "严重程度", "evidence", "to_check", "rule"]]
             .rename(columns={"store": "门店", "object": "对象", "type": "类型", "evidence": "证据",
                              "to_check": "建议核查", "rule": "触发规则"}),
             hide_index=True, height=420)
st.caption(f"当前筛选：{len(view)} 条。“多指标异常”来自 Isolation Forest，约 1% 的门店-日会被标记，只作提示（低）。")

if mode == D.SIM:
    st.subheader("用人工注入的异常检验识别能力")
    ev = U.load("anomaly_evaluation", U._mtime(D.config.DB_PATH))
    if len(ev):
        n = int(ev["是否识别"].sum())
        st.metric("注入的异常被识别", f"{n} / {len(ev)}")
        st.dataframe(ev.assign(是否识别=ev["是否识别"].map({True: "✅ 已识别", False: "❌ 未识别"})), hide_index=True)
        st.caption("模拟数据里人工注入了这些异常，所以可以检验“能不能找到”。真实数据没有标准答案，"
                   "因此不能宣称准确率；春节等节假日引起的波动会被标记为“低”，并在证据中注明。")
