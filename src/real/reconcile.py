"""对账：同一指标在不同系统里的数字是否一致。

不一致时不猜测、不强行调平，而是：标出差额 → 给出可能原因 → 标记“待财务确认”。
报告中门店一律使用展示代号（直营店1…），不出现真实店名。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

POSSIBLE_REASONS = ("可能原因（待财务确认）：外卖平台佣金/扣点、退款退货、团购核销按结算价入账、"
                    "储值卡赠送冲减收入、跨月入账或手工调整、含税/不含税口径不同。")


def status(pct: float) -> str:
    if pd.isna(pct):
        return "缺少对比数据"
    a = abs(pct)
    return "一致" if a <= 0.005 else ("轻微差异" if a <= 0.03 else "需核查")


def build_reconciliation(db_path: Path) -> dict[str, pd.DataFrame]:
    con = sqlite3.connect(db_path)
    try:
        pos = pd.read_sql("SELECT * FROM v_pos_store_month WHERE store_id LIKE 'D%'", con)
        pnl = pd.read_sql("SELECT store_id, month, revenue, cogs FROM v_direct_pnl_month", con)
        notes = pd.read_sql("SELECT store_id, month, note FROM store_pnl_monthly "
                            "WHERE line_item = '主营业务收入' AND note <> ''", con)
        inv = pd.read_sql("SELECT * FROM store_inventory_monthly", con)
        alias = dict(con.execute("SELECT store_id, alias FROM stores").fetchall())
    finally:
        con.close()
    # 某类数据没有上传时（例如只有收银流水），空表的列是 object 类型，先统一转成数字
    for df, keys in ((pnl, ("store_id", "month")), (inv, ("store_id", "month", "kind"))):
        for c in df.columns:
            if c not in keys:
                df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)

    # ---- 1. 收入：收银流水 vs 经营报表 vs 成本汇总表 ----
    goods = inv[inv["kind"] == "商品"][["store_id", "month", "reported_revenue", "reported_cost", "outbound_cost"]]
    rev = (pos.merge(pnl, on=["store_id", "month"], how="outer")
              .merge(goods, on=["store_id", "month"], how="outer"))
    rev = rev[rev["net_amount"].notna()]   # 只对有收银数据的门店-月份对账
    rev["diff_pnl"] = rev["revenue"] - rev["net_amount"]
    rev["pct_pnl"] = rev["diff_pnl"] / rev["net_amount"]
    rev["diff_inv"] = rev["reported_revenue"] - rev["net_amount"]
    rev["pct_inv"] = rev["diff_inv"] / rev["net_amount"]
    rev["status_pnl"] = rev["pct_pnl"].map(status)
    rev["status_inv"] = rev["pct_inv"].map(status)
    # 线索：如果差额全部来自外卖平台扣点，相当于外卖收入的百分之几？（仅作参考，不是结论）
    rev["implied_takeaway_fee"] = np.where((rev["diff_pnl"] < 0) & (rev["takeaway_amount"] > 0),
                                           -rev["diff_pnl"] / rev["takeaway_amount"], np.nan)
    rev = rev.merge(notes, on=["store_id", "month"], how="left")
    rev["alias"] = rev["store_id"].map(alias)

    # ---- 2. 成本：经营报表的主营业务成本 vs 成本汇总表的出库成本 ----
    cost = rev[["alias", "store_id", "month", "cogs", "outbound_cost"]].dropna(subset=["cogs", "outbound_cost"]).copy()
    cost["diff"] = cost["cogs"] - cost["outbound_cost"]
    cost["status"] = (cost["diff"] / cost["outbound_cost"]).map(status)

    # ---- 3. 库存恒等式：期初 + 入库 + 调入 − 调出 − 出库成本 − 赠品 − 试吃 − 报损 = 期末盘点 ----
    i = inv.fillna({c: 0.0 for c in ["transfer_in", "transfer_out", "gift_amount", "tasting_amount", "waste_amount"]})
    i["calc_closing"] = (i["opening_amount"] + i["inbound_amount"] + i["transfer_in"] - i["transfer_out"]
                         - i["outbound_cost"] - i["gift_amount"] - i["tasting_amount"] - i["waste_amount"])
    i["diff"] = i["count_amount"] - i["calc_closing"]
    i["status"] = np.where(i["diff"].abs() <= 1, "平衡", "不平衡")
    i["alias"] = i["store_id"].map(alias)
    return dict(revenue=rev.sort_values(["store_id", "month"]), cost=cost,
                inventory=i[["alias", "store_id", "month", "kind", "count_amount", "calc_closing", "diff", "status"]])


def _fmt(v, pct=False):
    if pd.isna(v):
        return "—"
    return f"{v:+.1%}" if pct else f"{v:,.0f}"


def write_reports(out_dir: Path, quality: dict, recon: dict, review: pd.DataFrame) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # ---- 数据质量报告 ----
    q = quality
    lines = ["# 真实数据质量报告", "",
             "> 数据来源：经授权的公司内部数据（AUTHORIZED_REAL），仅限本地使用，不得公开或提交 Git。", "",
             f"- 数据期间：{q['date_min']} ～ {q['date_max']}",
             f"- 门店：直营 {q['stores_direct']} 家（含报表中出现的已停业门店），加盟/合作 {q['stores_franchise']} 家",
             f"- 收银流水：{q['pos_rows']:,} 行，{q['pos_tickets']:,} 张小票",
             f"- **完全相同的商品行 {q['pos_identical_lines']:,} 行：保留**。按个/份销售的商品每扫一件记一行，属于真实交易，删除会少算收入。",
             f"- 不同导出文件之间重叠的记录：{q['pos_files_overlap']:,} 行（已去除）",
             f"- 退款行：{q['pos_refund_rows']:,} 行，合计 {q['pos_refund_amount']:,.0f} 元（保留为负数）",
             f"- 实收金额为 0 的行：{q['pos_zero_amount_rows']:,} 行（赠送、套餐子项等，保留）",
             f"- 计量单位：{q['pos_units']}；称重商品已按 1 斤 = 0.5 kg 换算",
             f"- 未识别门店的收银行：{q['pos_unmatched_store_rows']}；未识别门店的会员记录：{q['member_unmatched']}",
             (f"- 批发明细：{q['wholesale_rows']:,} 行（单据×存货），出库成本匹配率 {q['wholesale_cost_matched']:.1%}"
              if q.get("wholesale_cost_matched") is not None else "- 批发明细：未上传"),
             f"- 外键错误：{q['foreign_key_errors']}",
             "", "## 隐私处理", "",
             "- 会员姓名、手机号：读取时丢弃；会员编号做加盐哈希，无法还原",
             "- 员工/经手人/制单人姓名、员工工资：不读取",
             "- 加盟商个人姓名：只保留括号中的门店名，再替换为门店代号",
             "- 报告和展示一律使用门店代号", ""]
    if len(review):
        lines += ["## 门店名称匹配（需人工核对）", "",
                  f"共 {len(review)} 条，明细见 `store_name_review.csv`（含真实店名，仅本地查看）。", ""]
        review.to_csv(out_dir / "store_name_review.csv", index=False, encoding="utf-8-sig")
    (out_dir / "data_quality_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---- 对账报告 ----
    rev, cost, inv = recon["revenue"], recon["cost"], recon["inventory"]
    L = ["# 对账报告（直营门店）", "",
         "同一家门店、同一个月的收入在三个地方各有一个数字。差额 ≤0.5% 记为“一致”，≤3% 为“轻微差异”，>3% 为“需核查”。",
         "", f"> {POSSIBLE_REASONS}", "",
         "## 1. 收入对账（以收银流水为基准）", "",
         "| 门店 | 月份 | 收银实收 | 经营报表收入 | 差额 | 差额率 | 状态 | 成本汇总表收入 | 差额率 | 状态 | 外卖收入 | 若差额全来自外卖扣点，约合 | 报表该行备注 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rev.itertuples():
        L.append(f"| {r.alias} | {r.month} | {_fmt(r.net_amount)} | {_fmt(r.revenue)} | {_fmt(r.diff_pnl)} | "
                 f"{_fmt(r.pct_pnl, True)} | {r.status_pnl} | {_fmt(r.reported_revenue)} | {_fmt(r.pct_inv, True)} | "
                 f"{r.status_inv} | {_fmt(r.takeaway_amount)} | "
                 f"{'—' if pd.isna(r.implied_takeaway_fee) else f'{r.implied_takeaway_fee:.0%}'} | "
                 f"{r.note if isinstance(r.note, str) else ''} |")
    n_check = int((rev["status_pnl"] == "需核查").sum() + (rev["status_inv"] == "需核查").sum())
    has_diff = rev["diff_pnl"].fillna(0) < -1
    no_takeaway = int((has_diff & (rev["takeaway_amount"].fillna(0) == 0)).sum())
    over_100 = int((rev["implied_takeaway_fee"] > 1).sum())
    higher = int((rev["diff_pnl"] < 0).sum() + (rev["diff_inv"] < 0).sum())
    total = int(rev["diff_pnl"].notna().sum() + rev["diff_inv"].notna().sum())
    L += ["", "**结论**：",
          f"- 共 {n_check} 处“需核查”。{total} 组对比中有 {higher} 组是收银实收高于报表，方向与平台扣点、退款、团购结算价等因素一致。",
          f"- 外卖扣点不能单独解释差额：{no_takeaway} 组门店-月份没有外卖收入却仍有差额，"
          f"{over_100} 组差额超过外卖收入本身。说明还有其他原因（如团购按结算价入账、储值赠送冲减、手工调整）。",
          "- 差额率在各门店、各月份之间不固定，不能用一个统一比例修正。",
          "- **在财务确认口径之前：利润分析以经营报表收入为准；收银流水用于销量、品类结构、客单价、时段和预测分析。**",
          "", "## 2. 成本对账：经营报表主营业务成本 vs 成本汇总表出库成本", "",
          "| 门店 | 月份 | 报表成本 | 出库成本 | 差额 | 状态 |", "|---|---|---|---|---|---|"]
    for r in cost.itertuples():
        L.append(f"| {r.alias} | {r.month} | {_fmt(r.cogs)} | {_fmt(r.outbound_cost)} | {_fmt(r.diff)} | {r.status} |")
    L += ["", "## 3. 库存恒等式：期初 + 入库 + 调入 − 调出 − 出库成本 − 赠品 − 试吃 − 报损 = 期末盘点", "",
          "| 门店 | 月份 | 类别 | 期末盘点 | 公式推算 | 差额 | 状态 |", "|---|---|---|---|---|---|---|"]
    for r in inv.itertuples():
        L.append(f"| {r.alias} | {r.month} | {r.kind} | {_fmt(r.count_amount)} | {_fmt(r.calc_closing)} | "
                 f"{_fmt(r.diff)} | {r.status} |")
    bad = inv[inv["status"] == "不平衡"]
    if len(bad):
        round_hundreds = int((bad["diff"].round(0) % 100 == 0).sum())
        kinds = "、".join(sorted(bad["kind"].unique()))
        L += ["", f"**结论**：{len(bad)} 处不平衡，全部出现在“{kinds}”；其中 {round_hundreds} 处差额是整百元，"
              "看起来像手工调整或日杂入库未登记（待财务确认）。“商品”类全部平衡，说明商品成本的计算链条是完整的。"]
    (out_dir / "reconciliation_report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    rev.drop(columns=["note"]).to_csv(out_dir / "reconciliation_revenue.csv", index=False, encoding="utf-8-sig")
