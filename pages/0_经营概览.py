"""经营概览页。"""
import pandas as pd
import streamlit as st

from src import dashboard_data as D
from src import dashboard_ui as U

U.page_setup("经营概览")
mode, mk = U.sidebar()
U.upload_box()
U.alert_box(mode, mk)

if mode == D.SIM:
    m = U.sim("sim_company_monthly")
    months = m["month"].tolist()
    sel = st.select_slider("查看月份", options=months, value=months[-1])
    cur = m[m["month"] == sel].iloc[0]
    prev = m[m["month"] < sel].iloc[-1] if (m["month"] < sel).any() else None

    def delta(col):
        if prev is None or pd.isna(prev[col]) or prev[col] == 0:
            return None
        return f"{(cur[col] - prev[col]) / abs(prev[col]):+.1%} 环比"

    c = st.columns(4)
    c[0].metric("净销售收入", U.money(cur["net_revenue"]), delta("net_revenue"))
    c[1].metric("毛利率", U.pct(cur["gross_margin"]),
                None if prev is None else f"{(cur['gross_margin'] - prev['gross_margin']) * 100:+.1f} 个百分点")
    c[2].metric("经营利润", U.money(cur["operating_profit"]),
                None if prev is None else f"{cur['operating_profit'] - prev['operating_profit']:+,.0f} 元")
    c[3].metric("经营利润率", U.pct(cur["operating_margin"]))

    left, right = st.columns(2)
    with left:
        st.subheader("月度净销售收入")
        st.plotly_chart(U.bar(m, "month", "net_revenue", y_title="元"))
    with right:
        st.subheader("月度经营利润")
        m2 = m.assign(状态=m["operating_profit"].map(lambda v: "盈利" if v >= 0 else "亏损"))
        st.plotly_chart(U.bar(m2, "month", "operating_profit", color="状态",
                              cmap={"盈利": U.SERIES[0], "亏损": U.SERIES[1]}, y_title="元"))
    for text in D.insight_revenue_up_profit_down(m, revenue="net_revenue"):
        st.info("**自动发现：收入增长、利润下降**　" + text)
    U.table_view(m)

else:
    pnl = U.real("real_direct_pnl")
    start, end = U.real("real_date_range")
    st.caption(f"收银流水期间：{start} ～ {end}" + (f"；经营报表期间：{pnl['month'].min()} ～ {pnl['month'].max()}"
                                                  if len(pnl) else "；未上传直营门店经营报表"))

    if len(pnl):
        # ---- 直营门店：经营报表口径 ----
        st.subheader("直营门店（经营报表口径）")
        by_m = (pnl.groupby("month", as_index=False)[["revenue", "cogs", "gross_profit", "opex", "operating_profit"]]
                .sum())
        by_m["gross_margin"] = by_m["gross_profit"] / by_m["revenue"]
        by_m["operating_margin"] = by_m["operating_profit"] / by_m["revenue"]
        last, first = by_m.iloc[-1], by_m.iloc[0]
        c = st.columns(4)
        rev_last = mk.apply(by_m, ["revenue"]).iloc[-1]["revenue"]
        c[0].metric(f"{last['month']} 直营收入（{mk.unit}）", U.money(rev_last, mk))
        c[1].metric("毛利率", U.pct(last["gross_margin"]),
                    f"{(last['gross_margin'] - first['gross_margin']) * 100:+.1f} 个百分点（较 {first['month']}）")
        c[2].metric("经营利润率", U.pct(last["operating_margin"]),
                    f"{(last['operating_margin'] - first['operating_margin']) * 100:+.1f} 个百分点（较 {first['month']}）")
        c[3].metric("盈利门店数", f"{int((pnl[pnl['month'] == last['month']]['operating_profit'] > 0).sum())}"
                    f" / {pnl[pnl['month'] == last['month']]['store'].nunique()}")

        left, right = st.columns(2)
        with left:
            st.markdown("**各门店月度经营利润率**")
            cmap = U.color_map(pnl["store"])
            fig = U.bar(pnl, "month", "operating_margin", color="store", cmap=cmap, barmode="group", y_title="")
            fig.update_yaxes(tickformat=".0%")
            st.plotly_chart(fig)
        with right:
            st.markdown("**直营合计：收入、成本、费用**")
            long = mk.apply(by_m, ["revenue", "cogs", "opex"]).melt(
                id_vars="month", value_vars=["revenue", "cogs", "opex"], var_name="项目", value_name="金额")
            long["项目"] = long["项目"].map({"revenue": "收入", "cogs": "销售成本", "opex": "经营费用"})
            st.plotly_chart(U.bar(long, "month", "金额", color="项目", barmode="group",
                                  cmap={"收入": U.SERIES[0], "销售成本": U.SERIES[1], "经营费用": U.SERIES[2]},
                                  y_title=mk.unit))
    else:
        # 没有经营报表：用收银流水给出基本指标，利润相关功能提示需要哪份数据
        st.info("没有上传“直营门店经营报表”，利润、毛利率、费用相关的分析暂不可用；下面先用收银流水分析销售。"
                "可以到“数据管理”页看每项功能需要哪些数据。")
        hm = U.real("real_store_history")
        hm = hm[hm["sales"].notna()].groupby("month", as_index=False)["sales"].sum().sort_values("month")
        if len(hm):
            cur = hm.iloc[-1]
            prev = hm.iloc[-2] if len(hm) > 1 else None
            c = st.columns(3)
            c[0].metric(f"{cur['month']} 收银销售额（{mk.unit}）", U.money(mk.apply(hm, ["sales"]).iloc[-1]["sales"], mk),
                        None if prev is None else f"{cur['sales'] / prev['sales'] - 1:+.1%} 环比")
            c[1].metric("门店数", f"{U.real('real_store_history')['store'].nunique()}")
            c[2].metric("数据月份", f"{hm['month'].iloc[0]} ～ {hm['month'].iloc[-1]}")
            st.plotly_chart(U.bar(mk.apply(hm, ["sales"]), "month", "sales", y_title=mk.unit))

    # ---- 收银趋势 ----
    st.subheader("直营门店每日收银（7 日移动平均）")
    d = U.real("real_pos_daily")
    d = d[d["store_type"] == "直营"].sort_values("date")
    if not len(d):
        d = U.real("real_pos_daily").sort_values("date")
    d = mk.apply(d, ["net_amount"])
    d["7日均值"] = d.groupby("store")["net_amount"].transform(lambda s: s.rolling(7, min_periods=1).mean())
    st.plotly_chart(U.line(d, "date", "7日均值", color="store", cmap=U.color_map(d["store"]), y_title=mk.unit))

    # ---- 加盟批发 ----
    w = mk.apply(U.real("real_wholesale_monthly"), ["revenue_incl_tax", "cost_amount"])
    if len(w):
        st.subheader("总部向加盟店批发")
        c = st.columns(len(w))
        for i, r in enumerate(w.itertuples()):
            c[i].metric(f"{r.month} 批发收入（含税，{mk.unit}）", U.money(r.revenue_incl_tax, mk),
                        (f"毛利率 {r.gross_margin_incl_tax:.1%} · " if pd.notna(r.gross_margin_incl_tax) else "毛利率：缺出库成本 · ")
                        + f"{r.customers} 家加盟店", delta_color="off")

    if len(pnl):
        for text in D.insight_revenue_up_profit_down(by_m, show_amounts=not mk.enabled):
            st.info("**自动发现：收入增长、利润下降**　" + text)
        st.warning("**口径说明**：收银流水与经营报表的收入存在差额（详见“对账与数据质量”页）。"
                   "在财务确认之前，利润分析以经营报表为准；收银流水用于趋势、品类和预测。"
                   "批发毛利率按含税收入计算，偏保守。")
        U.table_view(mk.apply(pnl, ["revenue", "cogs", "gross_profit", "opex", "labor", "rent", "operating_profit"])
                     .drop(columns=["store_id"]), masker=mk)
