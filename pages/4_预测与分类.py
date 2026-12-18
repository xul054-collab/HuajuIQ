"""预测与分类：门店销量预测、商品 ABC-XYZ、门店分群、会员分层。"""
import pandas as pd
import streamlit as st

from src import dashboard_data as D
from src import dashboard_ui as U
from src.forecast import METHOD_NAMES
from src.segmentation import SEGMENT_ADVICE

U.page_setup("预测与分类")
mode, mk = U.sidebar()

t1, t2, t3, t4 = st.tabs(["📈 销量预测", "📦 商品 ABC-XYZ", "🏪 门店分群", "👥 会员分层"])

# ---------------------------------------------------------------------------
with t1:
    st.caption("预测每家门店未来 7 天的日销售额。所有特征只用预测起点当天及以前的数据，不会偷看未来；"
               "时间顺序切分：先用验证期选方法，再用测试期报告成绩。")
    try:
        r = U.cached("run_forecast", mode)
    except ValueError as e:
        r = None
        st.warning(f"数据不足，无法预测：{e}")
    if r is not None:
        info = r.info
        test = r.test.set_index("method")
        best_base = test.drop(index="model")["WAPE"].min()
        model_better = test.loc["model", "WAPE"] < best_base

        c = st.columns(4)
        c[0].metric("参与预测的门店", f"{info['stores']} 家")
        c[1].metric("最终采用的方法", info["chosen_name"], "由验证期决定", delta_color="off")
        c[2].metric("测试期误差 WAPE", f"{test.loc[r.chosen, 'WAPE']:.1%}", help="总绝对误差 ÷ 总销售额，越小越好")
        c[3].metric("模型 vs 最佳简单方法", f"{test.loc['model', 'WAPE']:.1%} vs {best_base:.1%}",
                    "模型更准" if model_better else "模型没有更准", delta_color="normal" if model_better else "inverse")
        if model_better:
            st.success(f"在测试期（{info['test_period']}），机器学习模型的误差低于两个简单方法。")
        else:
            st.info(f"在测试期（{info['test_period']}），机器学习模型**没有**超过简单方法，所以如实采用"
                    f"“{info['chosen_name']}”。数据只覆盖 {info['first_date']} ～ {info['last_date']}，"
                    "历史太短，模型学不到稳定规律；积累更多月份后再重新评估。")

        left, right = st.columns([3, 2])
        with left:
            stores = sorted(r.test_predictions["store"].unique())
            store = st.selectbox("选择门店", stores)
            tp = r.test_predictions[r.test_predictions["store"] == store]
            fu = r.future[r.future["store"] == store]
            long = pd.concat([
                tp[["date", "y"]].assign(系列="实际销售额").rename(columns={"y": "金额"}),
                tp[["date", r.chosen]].assign(系列=f"回测预测（{METHOD_NAMES[r.chosen]}）").rename(columns={r.chosen: "金额"}),
                fu[["date", "forecast"]].assign(系列="未来 7 天预测").rename(columns={"forecast": "金额"}),
            ])
            long = mk.apply(long, ["金额"])
            long["date"] = pd.to_datetime(long["date"]).dt.strftime("%Y-%m-%d")
            names = long["系列"].unique().tolist()
            fig = U.line(long, "date", "金额", color="系列", markers=True, y_title=mk.unit,
                         cmap={names[0]: U.SERIES[0], names[1]: U.SERIES[1], names[2]: U.SERIES[2]})
            fig.update_traces(selector=dict(name=names[2]), line_dash="dash")
            st.plotly_chart(fig)
            st.caption("预测是估计值，不是已经发生的销售；虚线为未来预测。")
        with right:
            st.markdown("**测试期各方法误差**")
            show = mk.apply(r.test.drop(columns=["method"]), ["MAE", "RMSE"])
            st.dataframe(show.style.format({"WAPE": "{:.1%}", "Bias": "{:+.1%}", "MAE": "{:,.1f}", "RMSE": "{:,.1f}"}),
                         hide_index=True)
            b = test.loc[r.chosen, "Bias"]
            st.caption(f"偏差 Bias：所选方法整体{'偏高' if b > 0 else '偏低'} {abs(b):.1%}。"
                       + ("偏高意味着按预测备货会略多，注意损耗。" if b > 0 else "偏低意味着按预测备货可能不足，注意缺货。"))
            st.markdown("**验证期（用于选方法）**")
            st.dataframe(r.validation.drop(columns=["method", "MAE", "RMSE"]).style.format({"WAPE": "{:.1%}", "Bias": "{:+.1%}"}),
                         hide_index=True)
            st.caption(f"验证期：{info['val_period']}；测试期：{info['test_period']}；训练样本 {info['train_samples']:,} 个。")

        st.markdown("**各门店测试期误差（WAPE）**")
        st.dataframe(r.test_by_store.rename(columns={"store": "门店"}).sort_values(METHOD_NAMES[r.chosen])
                     .style.format({v: "{:.1%}" for v in METHOD_NAMES.values()}), hide_index=True, height=260)
        fut = r.future.groupby("store", as_index=False)["forecast"].sum().rename(columns={"forecast": "未来7天合计"})
        U.table_view(mk.apply(fut, ["未来7天合计"]).rename(columns={"store": "门店"}), "查看未来 7 天预测（按门店合计）", mk)

# ---------------------------------------------------------------------------
with t2:
    st.caption("A 类 = 累计贡献前 70% 的商品，B = 接下来 20%，C = 最后 10%。"
               "X/Y/Z = 每周销量的波动程度（变异系数 <0.5 / <1.0 / ≥1.0）。")
    stype = "直营"
    if mode == D.REAL:
        stype = st.radio("门店类型", ["直营", "加盟"], horizontal=True, key="abc_type")
    abc = U.cached("abc_table", mode, stype)
    summary = abc.groupby("ABC").agg(商品数=("product", "size"), 销售占比=("share", "sum")).reset_index()
    c = st.columns(3)
    for i, r_ in enumerate(summary.itertuples()):
        c[i].metric(f"{r_.ABC} 类商品", f"{r_.商品数} 个", f"贡献 {r_.销售占比:.0%} 销售额", delta_color="off")

    top = abc.head(30)
    fig = U.bar(mk.apply(top, ["amount"]), "product", "amount", color="ABC",
                cmap={"A": U.SERIES[0], "B": U.SERIES[1], "C": U.SERIES[2]}, y_title=mk.unit, height=380)
    st.plotly_chart(fig)
    st.caption("销售额前 30 的商品。少数商品贡献了大部分销售额（帕累托分布）。")

    left, right = st.columns([2, 3])
    with left:
        st.markdown("**ABC × XYZ 商品数**")
        mat = pd.crosstab(abc["ABC"], abc["XYZ"]).reindex(index=["A", "B", "C"], columns=["X", "Y", "Z"], fill_value=0)
        st.dataframe(mat)
    with right:
        st.markdown("**各类别的管理建议**")
        adv = abc.groupby("class").agg(商品数=("product", "size"), 建议=("建议", "first")).reset_index()
        st.dataframe(adv.rename(columns={"class": "类别"}), hide_index=True)
    show = mk.apply(abc, ["amount"])[["product", "ABC", "XYZ", "amount", "share", "cum_share", "cv"]]
    show.columns = ["商品", "ABC", "XYZ", f"销售额（{mk.unit}）", "占比", "累计占比", "波动系数"]
    with st.expander("查看全部商品分类"):
        st.dataframe(show.style.format({f"销售额（{mk.unit}）": "{:,.1f}", "占比": "{:.2%}", "累计占比": "{:.1%}",
                                        "波动系数": "{:.2f}"}), hide_index=True)

# ---------------------------------------------------------------------------
with t3:
    if mode == D.SIM:
        st.info("模拟数据只有 5 家门店，样本太少，聚类结果没有意义，因此不做门店分群。"
                f"切换到“{D.mode_label(D.REAL)}”可以看到更多门店的分群结果。")
    else:
        cl, prof, info = U.cached("store_clusters", mode)
        if "k" not in info:
            st.info(info.get("note", "门店数量不足"))
        else:
            st.caption(f"K-Means 聚类：先标准化各指标，再用轮廓系数在 2~5 类中选最优，结果为 {info['k']} 类"
                       f"（轮廓系数 {info['silhouette']:.2f}，越接近 1 分得越清楚）。只包含营业 ≥60 天的门店。")
            cl["类别"] = "第 " + cl["cluster"].astype(int).astype(str) + " 类"
            cmap = U.color_map(cl["类别"])
            masked = mk.apply(cl, ["日均销售额"])
            feats = [c for c in cl.columns if c not in ("store", "cluster", "类别", "门店类型")]
            shares = [c for c in feats if c.endswith("占比")]          # 占比类特征：名称来自数据（如“某品类占比”）
            fmt = {c: ("{:.0%}" if c.endswith("占比") else "{:,.1f}") for c in feats}
            pairs = [("日均销售额", shares[0])] if shares else []
            if len(shares) >= 3:
                pairs.append((shares[1], shares[2]))
            elif len(shares) == 2:
                pairs.append(("客单价", shares[1]))
            cols = st.columns(max(len(pairs), 1))
            for (x, y), col in zip(pairs, cols):
                with col:
                    fig = U.scatter(masked, x, y, color="类别", cmap=cmap, hover_name="store", symbol="门店类型")
                    for axis, name in (("x", x), ("y", y)):
                        if name.endswith("占比"):
                            (fig.update_xaxes if axis == "x" else fig.update_yaxes)(tickformat=".0%")
                    st.plotly_chart(fig)
            p = mk.apply(prof, ["日均销售额"])
            p["cluster"] = "第 " + p["cluster"].astype(str) + " 类"
            st.dataframe(p.rename(columns={"cluster": "类别"}).style.format(fmt), hide_index=True)
            st.caption("“特征”列是与全部门店平均相比明显偏高（>20%）或偏低的指标。分群是描述性的，用来找相似门店、"
                       "对比经营模式，不代表门店好坏。")
            with st.expander("查看每家门店的类别"):
                st.dataframe(masked.drop(columns=["cluster"]).rename(columns={"store": "门店"}).style.format(fmt),
                             hide_index=True)

# ---------------------------------------------------------------------------
with t4:
    if mode == D.SIM:
        st.info("模拟数据里没有会员数据，因此无法做会员分层（参见“数据管理”页）。")
    else:
        seg = U.cached("member_segments", mode)
        if not len(seg):
            st.info("没有上传会员消费明细，因此无法做会员分层（参见“数据管理”页）。")
            st.stop()
        months = "会员数据只有月份、没有具体日期，所以用“最近活跃月份 + 活跃月数 + 消费金额”做简化版 RFM。"
        st.caption(months + " 会员身份已加密，无法对应到具体个人。")
        order = ["核心会员", "活跃会员", "新近/单月会员", "高价值流失风险", "沉睡会员"]
        g = seg.groupby("segment").agg(人数=("member_key", "size"), 消费金额=("amount", "sum")).reindex(order).reset_index()
        g["人数占比"] = g["人数"] / g["人数"].sum()
        g["金额占比"] = g["消费金额"] / g["消费金额"].sum()
        long = g.melt(id_vars="segment", value_vars=["人数占比", "金额占比"], var_name="指标", value_name="占比")
        fig = U.bar(long, "segment", "占比", color="指标", barmode="group",
                    cmap={"人数占比": U.SERIES[0], "金额占比": U.SERIES[1]})
        fig.update_yaxes(tickformat=".0%")
        fig.update_xaxes(categoryorder="array", categoryarray=order)
        st.plotly_chart(fig)
        g["建议"] = g["segment"].map(SEGMENT_ADVICE)
        cols = ["segment", "人数占比", "金额占比", "建议"] if mk.enabled else ["segment", "人数", "人数占比", "金额占比", "建议"]
        st.dataframe(g[cols].rename(columns={"segment": "会员分层"}).style.format(
            {"人数": "{:,.0f}", "人数占比": "{:.1%}", "金额占比": "{:.1%}"}), hide_index=True)
        st.caption("核心会员人数占比小、消费占比高，是典型的“少数会员贡献多数收入”。"
                   "“高价值流失风险”是召回优先级最高的人群。")
