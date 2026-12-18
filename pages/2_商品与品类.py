"""商品与品类：销售结构、重点商品、损耗。"""
import pandas as pd
import plotly.express as px
import streamlit as st

from src import dashboard_data as D
from src import dashboard_ui as U

U.page_setup("商品与品类")
mode, mk = U.sidebar()

if mode == D.SIM:
    pm = U.sim("sim_product_monthly")
    months = sorted(pm["month"].unique())
    a, b = st.select_slider("月份范围", options=months, value=(months[0], months[-1]))
    sel = pm[(pm["month"] >= a) & (pm["month"] <= b)]
    agg = sel.groupby(["product_name", "category"], as_index=False)[["net_quantity", "net_revenue", "gross_profit"]].sum()
    agg["gross_margin"] = agg["gross_profit"] / agg["net_revenue"]
    agg = agg.sort_values("gross_profit", ascending=False)

    st.subheader("各商品毛利（经营费用不分摊到单个商品，所以只算到毛利）")
    st.plotly_chart(U.bar(agg, "product_name", "gross_profit", y_title="元"))
    st.dataframe(agg.rename(columns={"product_name": "商品", "category": "类别", "net_quantity": "净销量(kg)",
                                     "net_revenue": "净销售额", "gross_profit": "毛利", "gross_margin": "毛利率"})
                 .style.format({"净销量(kg)": "{:,.1f}", "净销售额": "¥{:,.0f}", "毛利": "¥{:,.0f}", "毛利率": "{:.1%}"}),
                 hide_index=True)

    st.subheader("库存损耗率（报损量 / 可供销售量）")
    w = U.sim("sim_waste")
    w = w[(w["month"] >= a) & (w["month"] <= b)]
    pivot = (w.groupby(["store_id", "product_name"])[["waste_qty", "available_qty"]].sum()
             .assign(rate=lambda x: x["waste_qty"] / x["available_qty"])["rate"].unstack())
    fig = px.imshow(pivot, color_continuous_scale=["#cce3fd", "#84b9f3", "#257de0", "#0e3d7e"],
                    text_auto=".1%", aspect="auto", labels=dict(color="损耗率"))
    fig.update_layout(height=320, margin=dict(l=10, r=10, t=10, b=10))
    fig.update_xaxes(title=None)
    fig.update_yaxes(title=None)
    st.plotly_chart(fig)
    if pivot.notna().any().any():
        (worst_store, worst_prod), worst = pivot.stack().idxmax(), pivot.stack().max()
        st.caption(f"颜色越深，损耗率越高。所选期间损耗率最高的是 {worst_store} 的 {worst_prod}（{worst:.1%}），建议优先核查。")

else:
    start, end = U.real("real_date_range")
    dates = pd.date_range(start, end).strftime("%Y-%m-%d").tolist()
    c = st.columns([2, 1])
    a, b = c[0].select_slider("日期范围", options=dates, value=(dates[0], dates[-1]))
    stype = c[1].radio("门店类型", ["直营", "加盟"], horizontal=True)

    mix = mk.apply(U.real("real_category_mix", stype, a, b), ["net_amount"])
    by_cat = mix.groupby("category", as_index=False)["net_amount"].sum().sort_values("net_amount", ascending=False)
    by_cat["占比"] = by_cat["net_amount"] / by_cat["net_amount"].sum()
    left, right = st.columns(2)
    with left:
        st.markdown(f"**{stype}门店：品类销售额**")
        fig = U.bar(by_cat, "net_amount", "category", orientation="h", y_title="", text=by_cat["占比"].map("{:.0%}".format))
        fig.update_yaxes(autorange="reversed")
        fig.update_xaxes(title=mk.unit)
        st.plotly_chart(fig)
    with right:
        st.markdown("**渠道结构：门店 vs 外卖**")
        ch = mix.groupby("channel", as_index=False)["net_amount"].sum()
        ch["占比"] = ch["net_amount"] / ch["net_amount"].sum()
        st.plotly_chart(U.bar(ch, "channel", "net_amount", color="channel",
                              cmap={"门店": U.SERIES[0], "外卖": U.SERIES[1]}, y_title=mk.unit,
                              text=ch["占比"].map("{:.0%}".format)))

    st.subheader("销售额前 15 的商品")
    top = mk.apply(U.real("real_top_products", stype, a, b, 15), ["net_amount"])
    top["客单（每张小票）"] = top["net_amount"] / top["tickets"]
    if mk.enabled:   # 重量和小票数也能推算出经营规模，隐藏金额时一并隐藏
        top = top.drop(columns=["qty_kg", "tickets"])
    fig = U.bar(top, "net_amount", "product_name", orientation="h", height=480)
    fig.update_yaxes(autorange="reversed", title=None)
    fig.update_xaxes(title=mk.unit)
    st.plotly_chart(fig)
    st.dataframe(top.rename(columns={"product_name": "商品", "category": "品类", "net_amount": f"销售额（{mk.unit}）",
                                     "qty_kg": "称重销量(kg)", "tickets": "小票数"})
                 .style.format({f"销售额（{mk.unit}）": "{:,.1f}", "称重销量(kg)": "{:,.0f}",
                                "客单（每张小票）": "{:,.2f}"}, na_rep="—"), hide_index=True)
    st.caption("称重销量已按 1 斤 = 0.5 kg 换算；按份/个销售的商品没有重量，显示为 —。"
               "单个商品的毛利需要标准成本，目前只有“门店×月”的成本，暂不计算。")
