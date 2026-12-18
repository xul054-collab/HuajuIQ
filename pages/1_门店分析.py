"""门店分析：门店对比、成本结构、盈亏平衡模拟器。"""
import pandas as pd
import streamlit as st

from src import dashboard_data as D
from src import dashboard_ui as U

U.page_setup("门店分析")
mode, mk = U.sidebar()


def breakeven_simulator(default_fixed: float, default_cm: float, default_rev: float, unit: str):
    st.subheader("盈亏平衡模拟器")
    st.caption("假设价格、商品组合和成本结构在分析范围内保持稳定。贡献毛益率 = (收入 − 变动成本) / 收入。")
    c = st.columns(3)
    fixed = c[0].number_input(f"每月固定成本（{unit}）", min_value=0.0, value=float(round(default_fixed, 1)))
    cm = c[1].number_input("贡献毛益率", min_value=0.01, max_value=0.99, value=float(round(default_cm, 3)),
                           step=0.01, format="%.3f")
    rev = c[2].number_input(f"预计月营业额（{unit}）", min_value=0.0, value=float(round(default_rev, 1)))
    be = fixed / cm
    profit = rev * cm - fixed
    r = st.columns(3)
    r[0].metric("盈亏平衡营业额", f"{be:,.1f}")
    r[1].metric("预计经营利润", f"{profit:,.1f}")
    r[2].metric("安全边际", "—" if rev == 0 else f"{(rev - be) / rev:.1%}")


if mode == D.SIM:
    sm = U.sim("sim_store_monthly")
    months = sorted(sm["month"].unique())
    a, b = st.select_slider("月份范围", options=months, value=(months[0], months[-1]))
    sel = sm[(sm["month"] >= a) & (sm["month"] <= b)]
    agg = sel.groupby("store_name_alias", as_index=False)[
        ["net_revenue", "gross_profit", "opex", "labor", "rent", "waste_cost", "operating_profit"]].sum()
    for k in ("gross_profit", "operating_profit", "labor", "rent"):
        agg[f"{k}_ratio"] = agg[k] / agg["net_revenue"]
    agg = agg.sort_values("operating_profit", ascending=False)

    st.subheader("门店经营利润排名（经营利润 = 毛利 − 经营费用）")
    agg["状态"] = agg["operating_profit"].map(lambda v: "盈利" if v >= 0 else "亏损")
    st.plotly_chart(U.bar(agg, "store_name_alias", "operating_profit", color="状态",
                          cmap={"盈利": U.SERIES[0], "亏损": U.SERIES[1]}, y_title="元"))
    show = agg[["store_name_alias", "net_revenue", "gross_profit_ratio", "operating_profit_ratio",
                "labor_ratio", "rent_ratio"]].rename(columns={
        "store_name_alias": "门店", "net_revenue": "净销售收入", "gross_profit_ratio": "毛利率",
        "operating_profit_ratio": "经营利润率", "labor_ratio": "人工占比", "rent_ratio": "租金占比"})
    st.dataframe(show.style.format({"净销售收入": "¥{:,.0f}", "毛利率": "{:.1%}", "经营利润率": "{:.1%}",
                                    "人工占比": "{:.1%}", "租金占比": "{:.1%}"}), hide_index=True)
    st.caption("对低盈利门店，建议核查租金占比、客流（收入）和损耗，而不是直接得出关店或裁员的结论。")

    st.subheader("单店趋势")
    store = st.selectbox("选择门店", sorted(sm["store_name_alias"].unique()))
    one = sm[sm["store_name_alias"] == store]
    long = one.melt(id_vars="month", value_vars=["net_revenue", "gross_profit", "operating_profit"],
                    var_name="指标", value_name="金额")
    long["指标"] = long["指标"].map({"net_revenue": "净销售收入", "gross_profit": "毛利", "operating_profit": "经营利润"})
    st.plotly_chart(U.line(long, "month", "金额", color="指标", markers=True, y_title="元",
                           cmap={"净销售收入": U.SERIES[0], "毛利": U.SERIES[1], "经营利润": U.SERIES[2]}))

    tot = one.sum(numeric_only=True)
    fixed = (tot["rent"] + tot["utilities"]) / len(one) + 20000   # 房租、水电 + 固定人工（模拟口径）
    cm = (tot["gross_profit"] - tot["marketing"] - tot["waste_cost"] - 0.04 * tot["net_revenue"]) / tot["net_revenue"]
    breakeven_simulator(fixed, cm, tot["net_revenue"] / len(one), "元")

else:
    pnl = U.real("real_direct_pnl")
    if len(pnl):
        st.subheader("直营门店：经营报表口径对比")
        months = sorted(pnl["month"].unique())
        a, b = st.select_slider("月份范围", options=months, value=(months[0], months[-1]))
        sel = pnl[(pnl["month"] >= a) & (pnl["month"] <= b)]
        agg = sel.groupby("store", as_index=False)[["revenue", "gross_profit", "opex", "labor", "rent",
                                                    "operating_profit"]].sum()
        for k in ("gross_profit", "operating_profit", "labor", "rent"):
            agg[f"{k}_ratio"] = agg[k] / agg["revenue"]
        agg = agg.sort_values("operating_profit_ratio", ascending=False)

        cmap = U.color_map(pnl["store"])
        left, right = st.columns(2)
        with left:
            st.markdown("**经营利润率**")
            fig = U.bar(agg, "store", "operating_profit_ratio", color="store", cmap=cmap)
            fig.update_layout(showlegend=False)
            fig.update_yaxes(tickformat=".0%")
            st.plotly_chart(fig)
        with right:
            st.markdown("**费用结构：人工、租金占收入比例**")
            long = agg.melt(id_vars="store", value_vars=["labor_ratio", "rent_ratio"], var_name="项目", value_name="占比")
            long["项目"] = long["项目"].map({"labor_ratio": "人工占比", "rent_ratio": "租金占比"})
            fig = U.bar(long, "store", "占比", color="项目", barmode="group",
                        cmap={"人工占比": U.SERIES[0], "租金占比": U.SERIES[1]})
            fig.update_yaxes(tickformat=".0%")
            st.plotly_chart(fig)

        show = mk.apply(agg, ["revenue"])[["store", "revenue", "gross_profit_ratio", "operating_profit_ratio",
                                           "labor_ratio", "rent_ratio"]]
        show.columns = ["门店", f"收入（{mk.unit}）", "毛利率", "经营利润率", "人工占比", "租金占比"]
        st.dataframe(show.style.format({f"收入（{mk.unit}）": "{:,.1f}", "毛利率": "{:.1%}", "经营利润率": "{:.1%}",
                                        "人工占比": "{:.1%}", "租金占比": "{:.1%}"}), hide_index=True)
        st.caption("这些是待核查的线索，不是结论：例如人工占比高，可能是营业额低，也可能是排班问题，需要结合门店实际情况判断。")
    else:
        st.info("没有上传“直营门店经营报表”，门店利润和费用结构暂不可用。下面用收银流水比较各门店的销售。")
        h = U.real("real_store_history")
        h = h[h["sales"].notna()]
        if len(h):
            m = st.select_slider("月份", options=sorted(h["month"].unique()), value=h["month"].max())
            t = mk.apply(h[h["month"] == m], ["sales"]).sort_values("sales", ascending=False)
            fig = U.bar(t, "store", "sales", color="store", cmap=U.color_map(h["store"]), y_title=mk.unit)
            fig.update_layout(showlegend=False)
            st.plotly_chart(fig)
            show = t[["store", "sales", "avg_ticket", "takeaway_share", "sales_mom"]]
            show.columns = ["门店", f"收银销售额（{mk.unit}）", "客单价", "外卖占比", "环比"]
            st.dataframe(show.style.format({f"收银销售额（{mk.unit}）": "{:,.1f}", "客单价": "{:,.1f}",
                                            "外卖占比": "{:.1%}", "环比": "{:+.1%}"}, na_rep="—"), hide_index=True)

    f = mk.apply(U.real("real_franchise_ranking"), ["pos_sales", "purchases_from_hq", "hq_cost"])
    if not len(f) or f["purchases_from_hq"].isna().all():
        f = None
    if f is not None:
        f["进货/终端销售"] = f["purchases_from_hq"] / f["pos_sales"]
        st.subheader("加盟店：终端销售 vs 从总部进货")
        st.caption("同一家加盟店的两个视角：收银系统里卖给顾客的金额，和从总部批发进货的金额。"
                   "比例异常高或低的门店值得关注（例如可能从其他渠道进货，或者收银数据不完整）。")
        st.dataframe(f.rename(columns={"store": "门店", "pos_sales": f"终端销售（{mk.unit}）",
                                       "purchases_from_hq": f"从总部进货（{mk.unit}）", "hq_cost": f"总部成本（{mk.unit}）"})
                     .style.format({f"终端销售（{mk.unit}）": "{:,.1f}", f"从总部进货（{mk.unit}）": "{:,.1f}",
                                    f"总部成本（{mk.unit}）": "{:,.1f}", "进货/终端销售": "{:.0%}"}, na_rep="—"),
                     hide_index=True, height=360)

    if len(pnl):
        one_store = st.selectbox("盈亏平衡模拟：选择直营门店", sorted(pnl["store"].unique()))
        one = mk.apply(pnl[pnl["store"] == one_store], ["revenue", "gross_profit", "opex"])
        n = len(one)
        breakeven_simulator(one["opex"].sum() / n, one["gross_profit"].sum() / one["revenue"].sum(),
                            one["revenue"].sum() / n, mk.unit)
        st.caption("这里把经营费用全部视为固定成本、把毛利率当作贡献毛益率，是简化假设；可以手动调整输入。")
