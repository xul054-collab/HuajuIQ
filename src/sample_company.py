"""虚构的“示例企业”数据：格式和公司系统导出的 Excel 完全一致，内容全部由程序生成。

用途：演示版和公开网站没有真实数据，用它来展示上传、识别、对账、预测、分类和历史报告的完整流程。
- 示例品牌“示例卤味”，3 家直营店 + 8 家加盟店，地名全部虚构（“演示市”）；
- 基础数据：2026 年 6–8 月；另生成一套“9 月”文件，用于现场演示“拖入新数据 → 出现新月份和新报告”；
  9 月有全场八五折促销：收入上升、毛利率下降，上传后首页会自动发现“收入增长、利润下降”；
- 刻意包含真实数据里常见的情况：按件销售的重复行、退款、外卖平台扣点导致的收入差额、日杂库存不平等。

运行：python -m src.sample_company   （生成到 samples/ 文件夹）
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

import config

SAMPLE_DIR = config.ROOT / "samples"
BASE_MONTHS = ["2026-06", "2026-07", "2026-08"]
UPLOAD_MONTHS = ["2026-09"]
BRAND = "示例卤味"

DIRECT = [("D01", "东湖路", 60, 0.20, 0.05, 11000), ("D02", "西山路", 45, 0.00, 0.02, 9000),
          ("D03", "南门街", 50, 0.15, 0.08, 14000)]           # 关键词、日均小票、外卖占比、团购概率、月租金
FRANCHISE = [("北站路", 40, 0.25, 0.06, 1.3), ("学府路", 30, 0.10, 0.10, 0.8), ("滨江路", 35, 0.00, 0.02, 1.0),
             ("新华街", 25, 0.30, 0.08, 0.7), ("光明路", 45, 0.05, 0.03, 1.4), ("长青路", 20, 0.15, 0.05, 1.0),
             ("青年路", 28, 0.20, 0.12, 0.6), ("解放路", 38, 0.00, 0.04, 1.2)]   # 最后一列：鸭货偏好
PRODUCTS = [  # 编号, 名称, 单位, 单价, 小类
    ("10007", "酱牛肉", "13-斤", 68, "11-牛肉产品"), ("10012", "卤牛腱", "13-斤", 78, "11-牛肉产品"),
    ("10021", "卤牛肚", "13-斤", 58, "11-牛肉产品"), ("10132", "鸭头", "08-个", 6, "26-鸭货产品"),
    ("10133", "鸭翅", "08-个", 4, "26-鸭货产品"), ("10140", "鸭脖", "13-斤", 39, "26-鸭货产品"),
    ("10201", "卤豆干", "13-斤", 18, "30-素菜产品"), ("10202", "海带结", "13-斤", 16, "30-素菜产品"),
    ("10205", "卤蛋", "08-个", 2, "30-素菜产品"), ("90001", "团购双人套餐", "04-份", 49, "12-团购核销"),
]
WHOLESALE = [("91001", "酱牛肉 5kg/箱", "5kg/箱", 520), ("91002", "卤牛腱 5kg/箱", "5kg/箱", 610),
             ("92001", "鸭头 50只/箱", "50只/箱", 160), ("92002", "鸭脖 5kg/箱", "5kg/箱", 290),
             ("93001", "素菜组合 5kg/箱", "5kg/箱", 120)]
WEEKDAY = [0.9, 0.9, 0.95, 1.0, 1.1, 1.3, 1.25]
POS_HEADER = ["赠送", "折扣", "特价", "套餐", "临时商品", "门店名称", "营业日期", "操作日期", "交易流水号", "开台编号",
              "餐台/餐牌", "台卡号", "市别", "商品编号", "商品名称", "单位", "数量", "原价", "原商品金额", "做法原价",
              "原金额", "特价优惠金额", "会员优惠金额", "折扣率", "折扣金额", "赠送金额", "其他优惠金额", "单价",
              "做法加价", "商品金额", "小类名称", "大类名称", "点菜人", "点菜时间"]
OUT_HEADER = [None, "单据日期", "单据编号", "创建时间", "业务类型", "仓库编码", "仓库", "出库类别", "客户编码", "客户",
              "客户简称", "结算客户", "部门编码", "部门", "经手人编码", "经手人", "制单人", "审核人", "存货编码", "存货",
              "规格型号", "计量单位", "应发数量", "数量", "计量单位2", "应发数量2", "数量2", "成本价", "成本金额", "售价",
              "含税售价", "销售金额", "含税销售金额", "出库调整", "来源单据", "来源单号", "销售订单号", "入库单号"]


def store_name(road: str) -> str:
    return f"{BRAND}（演示市{road}店）"


def _save(path: Path, sheets: dict[str, list[list]]) -> None:
    wb = openpyxl.Workbook(write_only=True)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.save(path)


# ---------------------------------------------------------------------------
# 收银流水 + 会员（逐张小票模拟）
# ---------------------------------------------------------------------------
def _simulate_pos(rng, month: str, promo: bool = False):
    """promo=True：全场八五折促销、客流增加约 45%（用于演示“收入增长、利润下降”）。"""
    stores = [(f"D{i}", road, t, tw, gb, 1.0) for i, (_, road, t, tw, gb, _) in enumerate(DIRECT)] + \
             [(f"F{i}", road, t, tw, gb, duck) for i, (road, t, tw, gb, duck) in enumerate(FRANCHISE)]
    days = pd.date_range(f"{month}-01", pd.Period(month, "M").end_time.date(), freq="D")
    rows, member_rows = [], []
    for sid, road, base, tw, gb, duck in stores:
        name = store_name(road)
        weights = np.array([3, 1.5, 1, 2 * duck, 1.5 * duck, 2 * duck, 1, 1, 1, 0], float)
        weights /= weights.sum()
        for d in days:
            n = rng.poisson(base * WEEKDAY[d.day_of_week] / 2 * (1.45 if promo else 1.0))
            for k in range(n):
                ticket = f"{d:%Y%m%d}{k + 1:08d}"
                takeaway = rng.random() < tw
                table, big = ("外卖餐台", f"20-{BRAND}外卖") if takeaway else ("门店餐台", f"10-{BRAND}")
                member = sid.startswith("D") and rng.random() < 0.3
                mid = f"{rng.integers(1, 400):07d}-示例会员" if member else None
                lines = []
                if rng.random() < gb:
                    lines.append((PRODUCTS[9], 1))
                for _ in range(rng.integers(1, 4)):
                    p = PRODUCTS[rng.choice(9, p=weights[:9] / weights[:9].sum())]
                    if p[2] == "13-斤":
                        lines.append((p, round(float(rng.uniform(0.4, 2.0)), 1)))
                    else:
                        lines += [(p, 1)] * int(rng.integers(1, 4))      # 按件销售：每件一行（真实的“重复行”）
                if rng.random() < 0.002:
                    p, q = lines[0]
                    lines.append((p, -q))                                 # 退款
                for p, q in lines:
                    gross = round(q * p[3], 2)
                    amt = round(gross * (0.85 if promo else 1.0), 2)
                    r = dict.fromkeys(POS_HEADER)
                    r.update({"门店名称": name, "营业日期": d.strftime("%Y-%m-%d"), "交易流水号": ticket,
                              "商品编号": p[0], "商品名称": p[1], "单位": p[2], "数量": q, "原价": p[3],
                              "原金额": gross, "商品金额": amt, "餐台/餐牌": table, "小类名称": p[4], "大类名称": big,
                              "特价优惠金额": 0, "会员优惠金额": 0, "折扣金额": round(gross - amt, 2), "赠送金额": 0,
                              "其他优惠金额": 0, "折扣": "√" if promo else None, "点菜人": "收银台"})
                    rows.append([r[h] for h in POS_HEADER])
                    if mid:
                        member_rows.append([f"0001-{BRAND}", "01-直营店", "001-演示市", f"0001-{name}", mid,
                                            "100****0000", "01-演示卡", "01-普通会员", big, p[4], f"{p[0]}-{p[1]}",
                                            q, amt, amt])
    return rows, member_rows


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def generate(base_dir: Path = SAMPLE_DIR / "示例企业数据", upload_dir: Path = SAMPLE_DIR / "可上传的9月示例文件",
             seed: int = 7) -> None:
    rng = np.random.default_rng(seed)
    base_dir, upload_dir = Path(base_dir), Path(upload_dir)
    base_dir.mkdir(parents=True, exist_ok=True)
    upload_dir.mkdir(parents=True, exist_ok=True)
    (base_dir.parent / "direct_stores.csv").write_text(
        "store_id,alias,keywords\n" + "".join(f"{sid},直营店{i + 1},{road}\n" for i, (sid, road, *_) in enumerate(DIRECT)),
        encoding="utf-8")

    pnl_sheets, erp_sales, erp_out = {}, {}, {}
    opening = {sid: 15000.0 for sid, *_ in DIRECT}
    for month in BASE_MONTHS + UPLOAD_MONTHS:
        target = base_dir if month in BASE_MONTHS else upload_dir
        y, m = month.split("-")
        pos, member = _simulate_pos(rng, month, promo=month in UPLOAD_MONTHS)
        _save(target / f"销售明细{month}-01_{pd.Period(month, 'M').end_time.date()}.xlsx",
              {f"销售明细({month})": [POS_HEADER] + pos})
        _save(target / f"会员消费商品明细{month}-01_{pd.Period(month, 'M').end_time.date()}.xlsx",
              {"会员消费商品明细": [[f"会员消费商品明细({month}-01～{pd.Period(month, 'M').end_time.date()})"],
                                    ["品牌", "管理模式", "区域", "消费门店", "会员姓名", "手机号码", "卡类型", "会员等级",
                                     "商品大类", "商品小类", "商品名称", "数量", "原金额", "商品金额"]] + member})

        df = pd.DataFrame(pos, columns=POS_HEADER)
        df["takeaway"] = df["餐台/餐牌"] == "外卖餐台"
        by_store = df.groupby("门店名称").agg(sales=("商品金额", "sum"), gross=("原金额", "sum"))
        by_store["takeaway"] = df[df["takeaway"]].groupby("门店名称")["商品金额"].sum()
        by_store = by_store.fillna(0)

        # ---- 直营损益表（一个月一个 sheet）----
        header = ["类别", None, "总计"]
        for i, (_, road, *_) in enumerate(DIRECT):
            header += [f"[{i + 1:03d}]{road}店", None]
        header.append("备注")
        lines = {k: [] for k in ["主营业务收入", "主营业务成本", "毛利", "毛利率", "费用总合计", "06租赁费", "10职工薪酬",
                                 "03水电费", "08外卖平台服务费", "12营销推广费", "损益"]}
        inv_rows = [["门店", "期初金额", "本期入库", "本期出库", "调拨出库", "调拨入库", "盘点金额", None, "赠品金额", "试吃",
                     "报损", "出库", "门店", "门店收入", "成本"]]
        for i, (sid, road, _, tw, gb, rent) in enumerate(DIRECT):
            s = by_store.loc[store_name(road)]
            platform_fee = s.takeaway * 0.18
            revenue = round(s.sales - platform_fee - s.sales * float(rng.uniform(0.002, 0.012)), 2)
            # 成本跟着“卖出了多少货”（按原价计的销售额）走，打折不会让成本变少 → 促销月毛利率下降
            cogs = round(s.gross * (revenue / s.sales) * float(rng.uniform(0.57, 0.62)), 2)
            labor = round(7000 + 0.04 * revenue, 2)
            util = round(float(rng.uniform(2500, 3500)), 2)
            mkt = round(float(rng.uniform(800, 2500)), 2)
            opex = round(rent + labor + util + platform_fee + mkt, 2)
            for k, v in zip(lines, [revenue, cogs, revenue - cogs, (revenue - cogs) / revenue, opex, rent, labor, util,
                                     round(platform_fee, 2), mkt, revenue - cogs - opex]):
                lines[k].append(v)
            # 库存与成本：期初 + 入库 − 出库 − 赠品 − 试吃 − 报损 = 期末盘点（日杂偶尔不平，模拟手工调整）
            gift, tasting, waste = (round(float(rng.uniform(100, 300)), 2), round(float(rng.uniform(300, 700)), 2),
                                    round(float(rng.uniform(50, 250)), 2))
            inbound = round(cogs + float(rng.uniform(-1500, 1500)) + gift + tasting + waste, 2)
            count = round(opening[sid] + inbound - cogs - gift - tasting - waste, 2)
            inv_rows.append([f"{road}店商品", opening[sid], inbound, cogs, 0, 0, count, None, gift, tasting, waste, cogs,
                             f"{road}店", round(revenue * 0.985, 2), cogs])
            opening[sid] = count
            d_open, d_in, d_out = 2000.0, round(float(rng.uniform(800, 1500)), 2), round(float(rng.uniform(700, 1400)), 2)
            adjust = 300 if (month == "2026-07" and sid == "D02") else 0
            inv_rows.append([f"{road}店日杂", d_open, d_in, d_out, 0, 0, round(d_open + d_in - d_out + adjust, 2), None,
                             0, 0, 0])
        inv_rows.append(["办公室"])
        _save(target / f"{y}.{int(m)}月成本直营门店.xlsx", {"汇总": inv_rows})

        sheet = [header, [None, None, "总计"] + ["金额", "收入占比"] * len(DIRECT)]
        for k, vals in lines.items():
            a, b = (k, None) if not k[:2].isdigit() else ("销售费用" if k == "06租赁费" else None, k)
            row = [a, b, None if k == "毛利率" else round(sum(vals), 2)]
            for v in vals:
                row += [round(v, 4 if k == "毛利率" else 2), None]
            sheet.append(row)
        pnl_sheets.setdefault(target, {})[f"{int(m)}月"] = sheet

        # ---- 总部批发（加盟店每周进货）+ 出库成本 ----
        for j, (road, *_rest) in enumerate(FRANCHISE):
            weekly = by_store.loc[store_name(road)].sales * 0.55 / 4.3
            for w, monday in enumerate(pd.date_range(f"{month}-01", pd.Period(month, "M").end_time.date(), freq="W-MON")):
                doc = f"XS-{monday:%Y%m%d}{j:02d}"
                for code, item, spec, price in WHOLESALE:
                    qty = max(1, int(round(weekly * float(rng.uniform(0.15, 0.25)) / price)))
                    amt = qty * price
                    cust = (f"10{j + 1:04d}", f"加盟商{j + 1:02d}（演示市{road}店）")
                    erp_sales.setdefault(target, []).append(
                        [None, monday.strftime("%Y-%m-%d"), doc, "", cust[0], cust[1], code, item, spec, "箱", qty, price,
                         amt, None])
                    out = dict(zip(OUT_HEADER, [None] * len(OUT_HEADER)))
                    out.update({"单据日期": monday.strftime("%Y-%m-%d"), "单据编号": doc.replace("XS", "CK"),
                                "业务类型": "普通销售", "出库类别": "销售出库", "客户编码": cust[0], "客户": cust[1],
                                "存货编码": code, "存货": item, "数量": qty, "成本金额": round(amt * 0.86, 2),
                                "含税销售金额": amt, "来源单据": "销货单", "来源单号": doc})
                    erp_out.setdefault(target, []).append([out[h] for h in OUT_HEADER])

    head = [[None], [None, "销货单明细表"], [None], [None], [None, "单据日期:", "示例期间"], [None], [None]]
    for target in (base_dir, upload_dir):
        tag = "6-8月" if target == base_dir else "9月"
        _save(target / f"直营门店经营报表{tag}.xlsx", pnl_sheets[target])
        _save(target / f"销货单明细表{tag}.xlsx",
              {"第一页": head + [[None, "单据日期", "单据编号", "创建时间", "客户编码", "客户", "存货编码", "存货",
                                    "规格型号", "销售单位", "数量", "含税单价", "含税金额", "成本价"]] + erp_sales[target]})
        _save(target / f"销售出库单明细表{tag}.xlsx", {"第一页": head[:6] + [OUT_HEADER] + erp_out[target]})

    info = [["示例门店一览表（虚构）"],
            ["序号", "地区", "门店名称", "试营业时间", "开业时间", "营业状态", "门店面积(m²)", "门店租金（元/年）",
             "人员构成(人）", "员工工资（元/人）", "转让费（元）", "押金（元）", "装修费(元）", "展示柜（元/台）", "收银系统（元/台）"]]
    for i, road in enumerate([d[1] for d in DIRECT] + [f[0] for f in FRANCHISE]):
        info.append([i + 1, "演示省演示市", store_name(road), f"2024.{i % 12 + 1:02d}.01-2024.{i % 12 + 1:02d}.03",
                     None, "在营", f"{25 + i * 2}m²", 40000 + i * 3000, 2, None, 0, 0, 0, 0, 0])
    _save(base_dir / "示例门店信息.xlsx", {"在营": info})


if __name__ == "__main__":
    import time
    t = time.time()
    generate()
    print(f"[sample] 示例企业数据已生成 → {SAMPLE_DIR}（{time.time() - t:.1f} 秒）")
    for p in sorted(SAMPLE_DIR.rglob("*.xlsx")):
        print(f"  {p.relative_to(SAMPLE_DIR)}  {p.stat().st_size // 1024} KB")
