"""对账与数据质量：数字从哪来、能不能信。"""
import pandas as pd
import streamlit as st

import config
from src import dashboard_data as D
from src import dashboard_ui as U

U.page_setup("对账与数据质量")
mode, mk = U.sidebar()

if mode == D.SIM:
    p = config.OUTPUT_DIR / "data_quality_report.md"
    if not p.exists():
        st.warning("还没有报告，请先运行 python -m src.pipeline")
        st.stop()
    rep = D.parse_md_report(p.read_text(encoding="utf-8"))
    checks, fixes = rep.get("验证检查", pd.DataFrame()), rep.get("清洗处理", pd.DataFrame())
    n_pass = int((checks["结果"] == "通过").sum()) if len(checks) else 0
    c = st.columns(4)
    c[0].metric("数据质量检查", f"{n_pass} / {len(checks)} 通过")
    c[1].metric("清洗修正（行）", f"{pd.to_numeric(fixes.get('行数'), errors='coerce').sum():,.0f}" if len(fixes) else "0")
    c[2].metric("检查类别", f"{checks['类别'].nunique() if len(checks) else 0} 类")
    c[3].metric("库存对账", "全部平衡" if len(checks) and (checks[checks["类别"] == "库存"]["结果"] == "通过").all()
                else "有差异")

    left, right = st.columns([2, 3])
    with left:
        st.subheader("清洗处理")
        st.caption("模拟的“系统导出”里故意放了一些脏数据，清洗脚本把它们找出来并处理。")
        st.dataframe(fixes, hide_index=True)
    with right:
        st.subheader("验证检查")
        cats = ["全部"] + sorted(checks["类别"].unique().tolist()) if len(checks) else ["全部"]
        pick = st.radio("类别", cats, horizontal=True, label_visibility="collapsed")
        view = checks if pick == "全部" else checks[checks["类别"] == pick]
        st.dataframe(view, hide_index=True, height=320)

    st.subheader("人工注入的经营异常（后续异常检测的标准答案）")
    f = config.SYNTHETIC_DIR / "injected_anomalies.csv"
    if f.exists():
        st.dataframe(pd.read_csv(f, encoding="utf-8-sig"), hide_index=True)
else:
    rec = U.real("real_reconciliation")
    rev = mk.apply(rec["revenue"], ["net_amount", "revenue", "reported_revenue", "diff_pnl", "diff_inv",
                                    "takeaway_amount"])

    has_recon = rev[["pct_pnl", "pct_inv"]].notna().any().any() or len(rec["inventory"])
    if has_recon:
        st.subheader("1. 收入对账：同一门店、同一月份，三个系统的收入")
        st.markdown("差额率 ≤0.5% 为**一致**，≤3% 为**轻微差异**，>3% 为**需核查**。")
        long = rev.melt(id_vars=["alias", "month"], value_vars=["pct_pnl", "pct_inv"], var_name="对比", value_name="差额率")
        long["对比"] = long["对比"].map({"pct_pnl": "经营报表 vs 收银", "pct_inv": "成本汇总表 vs 收银"})
        long["门店-月份"] = long["alias"] + " " + long["month"]
        long = long.dropna(subset=["差额率"])
        fig = U.bar(long, "门店-月份", "差额率", color="对比", barmode="group",
                    cmap={"经营报表 vs 收银": U.SERIES[0], "成本汇总表 vs 收银": U.SERIES[1]}, height=400)
        for y in (-0.03, 0.03):
            fig.add_hline(y=y, line_dash="dot", line_color=U.GRAY, annotation_text="±3% 核查线",
                          annotation_font_color=U.TEXT_2)
        fig.update_yaxes(tickformat=".0%")
        st.plotly_chart(fig)

        show = rev[["alias", "month", "net_amount", "revenue", "pct_pnl", "status_pnl", "reported_revenue", "pct_inv",
                    "status_inv", "takeaway_amount", "implied_takeaway_fee"]].copy()
        show.columns = ["门店", "月份", f"收银实收（{mk.unit}）", f"经营报表收入（{mk.unit}）", "差额率①", "状态①",
                        f"成本汇总表收入（{mk.unit}）", "差额率②", "状态②", f"外卖收入（{mk.unit}）", "若全来自外卖扣点约合"]
        money_cols = [c for c in show.columns if mk.unit in c]
        st.dataframe(show.style.format({**{c: "{:,.1f}" for c in money_cols}, "差额率①": "{:+.1%}", "差额率②": "{:+.1%}",
                                        "若全来自外卖扣点约合": "{:.0%}"}, na_rep="—"), hide_index=True)
        st.info("**可能原因（待财务确认）**：外卖平台佣金/扣点、退款退货、团购核销按结算价入账、储值卡赠送冲减收入、"
                "跨月入账或手工调整、含税/不含税口径不同。\n\n"
                "“若全来自外卖扣点约合”超过 100%，或者门店没有外卖却仍有差额，说明外卖扣点不是唯一原因。\n\n"
                "**在财务确认之前，利润分析以经营报表收入为准，收银流水用于趋势、品类和预测。**")

        left, right = st.columns(2)
        with left:
            st.subheader("2. 成本对账")
            cost = mk.apply(rec["cost"], ["cogs", "outbound_cost", "diff"])
            st.dataframe(cost[["alias", "month", "cogs", "outbound_cost", "diff", "status"]]
                         .rename(columns={"alias": "门店", "month": "月份", "cogs": "报表成本", "outbound_cost": "出库成本",
                                          "diff": "差额", "status": "状态"})
                         .style.format({"报表成本": "{:,.1f}", "出库成本": "{:,.1f}", "差额": "{:,.1f}"}), hide_index=True)
        with right:
            st.subheader("3. 库存恒等式")
            st.caption("期初 + 入库 + 调入 − 调出 − 出库成本 − 赠品 − 试吃 − 报损 = 期末盘点")
            inv = mk.apply(rec["inventory"], ["count_amount", "calc_closing", "diff"])
            st.dataframe(inv[["alias", "month", "kind", "count_amount", "calc_closing", "diff", "status"]]
                         .rename(columns={"alias": "门店", "month": "月份", "kind": "类别", "count_amount": "期末盘点",
                                          "calc_closing": "公式推算", "diff": "差额", "status": "状态"})
                         .style.format({"期末盘点": "{:,.1f}", "公式推算": "{:,.1f}", "差额": "{:,.1f}"}),
                         hide_index=True, height=360)
    else:
        st.info("对账需要至少两套数据互相核对：收银销售流水 + 直营门店经营报表，或收银销售流水 + 门店月度库存与成本汇总。"
                "目前只有收银流水，所以没有对账结果；下面的数据质量报告仍然可以看。")

    st.subheader("4. 数据质量报告")
    if mk.enabled:
        st.caption("“隐藏金额”模式下不显示原始报告（报告中含有具体金额）。关闭侧边栏的“隐藏金额”即可查看。")
    else:
        text = D.real_quality_report()
        # 去掉报告自带的一级标题，避免和页面小标题重复
        text = "\n".join(l for l in text.splitlines() if not l.startswith("# "))
        st.markdown(text if text else "还没有报告，请先运行 python -m src.real.build_real_db")
