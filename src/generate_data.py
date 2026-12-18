"""生成可复现的模拟经营数据（鲜牛肉零售门店场景）。

运行：python -m src.generate_data

设计思路（“已知的数据生成过程”）：
    每日需求 = 基础销量(SKU) × 门店系数 × 星期效应 × 季节效应 × 节假日效应
              × 促销提升 × 注入异常 × 随机噪声
然后按“补货到目标库存”的规则模拟采购、库存、报损、调拨，
用移动加权平均法计算销售成本 (COGS)，最后生成费用。

因为我们知道数据是怎么生成的，后续可以检验：
- 预测模型有没有学到星期/季节/促销效应；
- 异常检测能不能找出我们人工注入的异常（标准答案在 injected_anomalies.csv）。

输出到 data/synthetic/raw_export/，模拟“企业系统导出的原始 CSV”，
其中故意加入少量脏数据（重复行、日期格式不一致等），留给 clean_data.py 处理。
全部数据为模拟数据，不代表任何真实企业经营情况。
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

import config

# ---------------------------------------------------------------------------
# 1. 主数据：门店、商品
# ---------------------------------------------------------------------------
STORES = [
    # store_id, 别名, 区域, 开业日期, 客流系数, 月租金
    ("S01", "门店A", "城东", "2019-05-01", 1.30, 45000),
    ("S02", "门店B", "城西", "2020-09-15", 1.00, 28000),
    ("S03", "门店C", "城南", "2021-03-20", 0.90, 24000),
    ("S04", "门店D", "新区", "2024-11-01", 0.70, 40000),   # 新店：客流低、租金高 → 设计为亏损
    ("S05", "门店E", "城北", "2022-06-10", 1.10, 30000),
]

PRODUCTS = [
    # product_id, 名称, 类别, 保质期(天), 基础日销量kg, 标价元/kg, 基础进价元/kg, 每日变质率, 供应商
    ("P01", "牛腱", "鲜切", 3, 12, 102, 62, 0.060, "供应商甲"),
    ("P02", "牛腩", "鲜切", 3, 15, 92, 55, 0.060, "供应商甲"),
    ("P03", "牛里脊", "高端鲜切", 3, 5, 175, 110, 0.060, "供应商甲"),
    ("P04", "肥牛卷", "冷冻", 30, 14, 82, 48, 0.004, "供应商乙"),
    ("P05", "西冷牛排", "高端鲜切", 4, 4, 145, 88, 0.045, "供应商甲"),
    ("P06", "牛肋条", "鲜切", 3, 8, 75, 45, 0.060, "供应商甲"),
    ("P07", "牛骨", "副产品", 4, 10, 23, 10, 0.040, "供应商乙"),
    ("P08", "牛肉丸", "加工品", 10, 9, 60, 32, 0.015, "供应商乙"),
    ("P09", "牛杂", "副产品", 2, 6, 47, 26, 0.080, "供应商乙"),
    ("P10", "牛尾", "高端鲜切", 4, 3, 123, 75, 0.045, "供应商甲"),
]

# 库存覆盖天数（补货目标 = 预计日需求 × 覆盖天数）
COVER_DAYS = {"鲜切": 1.6, "高端鲜切": 1.8, "副产品": 1.6, "冷冻": 5.0, "加工品": 3.0}

WEEKDAY_EFFECT = [0.90, 0.90, 0.95, 1.00, 1.10, 1.25, 1.20]  # 周一 … 周日

# 模拟用的近似节假日日历（仅用于生成数据，不作为官方放假安排依据）
HOLIDAY_RANGES = [
    ("2025-10-01", "2025-10-08", "国庆节/中秋节", 1.15),
    ("2026-01-01", "2026-01-03", "元旦", 1.10),
    ("2026-02-15", "2026-02-23", "春节", 0.80),
    ("2026-04-04", "2026-04-06", "清明节", 1.05),
    ("2026-05-01", "2026-05-05", "劳动节", 1.15),
    ("2026-06-19", "2026-06-21", "端午节", 1.10),
]
PRE_CNY = ("2026-02-01", "2026-02-14", 1.50)  # 春节前备货高峰（非法定假日）

# ---------------------------------------------------------------------------
# 2. 人工注入的经营异常（后续异常检测的“标准答案”）
# ---------------------------------------------------------------------------
ANOMALIES = [
    dict(anomaly_id="A1", type="成本异常上涨", store_id="ALL", product_id="P02",
         start="2026-03-01", end="2026-06-30", factor=1.25,
         description="牛腩进货单价上涨约 25%（模拟供应商涨价）"),
    dict(anomaly_id="A2", type="损耗率过高", store_id="S03", product_id="ALL_FRESH",
         start="2026-01-10", end="2026-01-23", factor=3.5,
         description="门店C 鲜品每日变质率约 3.5 倍（模拟冷柜故障）"),
    dict(anomaly_id="A3", type="销量骤降", store_id="S02", product_id="ALL",
         start="2026-04-13", end="2026-04-19", factor=0.60,
         description="门店B 需求下降约 40%（模拟门前道路施工）"),
    dict(anomaly_id="A4", type="收入增长但利润下降", store_id="ALL", product_id="P01-P05",
         start="2026-05-01", end="2026-05-31", factor=0.80,
         description="5 月大促：P01–P05 八折，销量上升，收入增加但毛利率明显下降"),
    dict(anomaly_id="A5", type="费用占比变动", store_id="S05", product_id="-",
         start="2026-05-01", end="2026-06-30", factor=1.30,
         description="门店E 固定人工成本上升约 30%（模拟新增员工）"),
]

BIG_PROMO_PRODUCTS = {"P01", "P02", "P03", "P04", "P05"}
BIG_PROMO_DISCOUNT = 0.20
BIG_PROMO_UPLIFT = 1.45
SMALL_PROMO_DISCOUNT = 0.15
SMALL_PROMO_UPLIFT = 1.35


def _in_range(d: pd.Timestamp, start: str, end: str) -> bool:
    return pd.Timestamp(start) <= d <= pd.Timestamp(end)


def build_holidays(dates: pd.DatetimeIndex) -> pd.DataFrame:
    rows = []
    for d in dates:
        name, flag = None, 0
        for s, e, n, _ in HOLIDAY_RANGES:
            if _in_range(d, s, e):
                name, flag = n, 1
        rows.append((d.strftime("%Y-%m-%d"), flag, name))
    return pd.DataFrame(rows, columns=["date", "holiday_flag", "holiday_name"])


def calendar_factor(d: pd.Timestamp) -> float:
    """季节 × 节假日效应。冬季（火锅季）需求更高，峰值约在 1 月中旬。"""
    doy = d.day_of_year
    season = 1 + 0.15 * math.cos(2 * math.pi * (doy - 15) / 365)
    hol = 1.0
    for s, e, _, f in HOLIDAY_RANGES:
        if _in_range(d, s, e):
            hol = f
    if _in_range(d, PRE_CNY[0], PRE_CNY[1]):
        hol = PRE_CNY[2]
    return season * hol


def build_promo_calendar(rng: np.random.Generator, dates: pd.DatetimeIndex) -> dict:
    """返回 {(date_str, store_id, product_id): (discount, uplift)}。

    - 日常小促销：每个门店×SKU 每年约 6 次，每次 3 天，85 折；
    - 5 月大促（异常 A4）：所有门店 P01–P05 八折。
    """
    promo = {}
    n_days = len(dates)
    for sid, *_ in STORES:
        for pid, *_ in PRODUCTS:
            starts = rng.choice(n_days - 3, size=6, replace=False)
            for st in starts:
                for k in range(3):
                    ds = dates[st + k].strftime("%Y-%m-%d")
                    promo[(ds, sid, pid)] = (SMALL_PROMO_DISCOUNT, SMALL_PROMO_UPLIFT)
    for d in dates:
        if _in_range(d, "2026-05-01", "2026-05-31"):
            ds = d.strftime("%Y-%m-%d")
            for sid, *_ in STORES:
                for pid in BIG_PROMO_PRODUCTS:
                    promo[(ds, sid, pid)] = (BIG_PROMO_DISCOUNT, BIG_PROMO_UPLIFT)
    return promo


def generate(seed: int = config.SEED,
             start: str = config.START_DATE,
             end: str = config.END_DATE) -> dict[str, pd.DataFrame]:
    """生成全部干净的模拟表，返回 {表名: DataFrame}。"""
    rng = np.random.default_rng(seed)
    dates = pd.date_range(start, end, freq="D")
    start_ts = dates[0]

    stores_df = pd.DataFrame(
        [(s[0], s[1], s[2], s[3]) for s in STORES],
        columns=["store_id", "store_name_alias", "region", "opening_date"])
    products_df = pd.DataFrame(
        [(p[0], p[1], p[2], "kg", p[3]) for p in PRODUCTS],
        columns=["product_id", "product_name", "category", "unit", "shelf_life_days"])
    holidays_df = build_holidays(dates)

    store_info = {s[0]: s for s in STORES}
    prod_info = {p[0]: p for p in PRODUCTS}
    promo = build_promo_calendar(rng, dates)

    # ---- 库存状态（每个门店×SKU）----
    inv = {}       # 当前库存 kg
    avg_cost = {}  # 移动加权平均成本 元/kg
    pending = {}   # 明天到货的订单 kg
    for sid, *_ in STORES:
        for pid, *_ in PRODUCTS:
            p = prod_info[pid]
            est = p[4] * store_info[sid][4]
            inv[(sid, pid)] = round(est * COVER_DAYS[p[2]], 2)
            avg_cost[(sid, pid)] = float(p[6])
            pending[(sid, pid)] = 0.0

    sales_rows, purchase_rows, inv_rows, waste_cost_rows = [], [], [], []
    promo_days = {}  # (date, store) -> 是否有促销（用于营销费用）
    sale_n = purchase_n = 0

    def planned_demand(d: pd.Timestamp, sid: str, pid: str) -> float:
        """店长“计划口径”的预计需求：已知日历和促销计划，不知道随机波动和异常。"""
        p = prod_info[pid]
        ds = d.strftime("%Y-%m-%d")
        uplift = promo.get((ds, sid, pid), (0, 1.0))[1]
        return p[4] * store_info[sid][4] * WEEKDAY_EFFECT[d.day_of_week] * calendar_factor(d) * uplift

    for i, d in enumerate(dates):
        ds = d.strftime("%Y-%m-%d")
        months_since = (d.year - start_ts.year) * 12 + d.month - start_ts.month
        is_month_end = (d + pd.Timedelta(days=1)).day == 1
        price_mult = 1.03 if d >= pd.Timestamp("2026-01-01") else 1.0  # 2026 年初调价 3%

        # ---- (a) 到货：昨天下的订单今天入库 ----
        received = {}
        for key, q in pending.items():
            sid, pid = key
            received[key] = 0.0
            if q <= 0:
                continue
            p = prod_info[pid]
            unit_cost = p[6] * (1 + 0.004 * months_since) * (1 + rng.normal(0, 0.02))
            if pid == "P02" and d >= pd.Timestamp("2026-03-01"):      # 异常 A1
                unit_cost *= 1.25
            unit_cost = round(unit_cost, 2)
            purchase_n += 1
            purchase_rows.append((f"PU{purchase_n:07d}", ds, sid, pid, q, unit_cost,
                                  round(q * unit_cost, 2), p[8]))
            old_q = max(inv[key], 0.0)
            avg_cost[key] = (old_q * avg_cost[key] + q * unit_cost) / (old_q + q)
            inv[key] = round(inv[key] + q, 2)
            received[key] = q
            pending[key] = 0.0

        # ---- (b) 调拨：每两周门店A 向门店D 调拨少量高端鲜切 ----
        t_in = {k: 0.0 for k in inv}
        t_out = {k: 0.0 for k in inv}
        if i % 14 == 3:
            for pid in ("P03", "P05"):
                src, dst = ("S01", pid), ("S04", pid)
                q = round(min(2.0, inv[src] * 0.2), 2)
                if q > 0:
                    inv[src] = round(inv[src] - q, 2)
                    old_q = max(inv[dst], 0.0)
                    avg_cost[dst] = (old_q * avg_cost[dst] + q * avg_cost[src]) / (old_q + q)
                    inv[dst] = round(inv[dst] + q, 2)
                    t_out[src], t_in[dst] = q, q

        for sid, *_ in STORES:
            for pid, *_ in PRODUCTS:
                key = (sid, pid)
                p = prod_info[pid]
                # 期初 = 今天到货/调拨前的库存（由当前库存反推）
                opening = round(inv[key] - received[key] - t_in[key] + t_out[key], 2)

                # ---- (c) 真实需求（含随机噪声和注入异常）----
                disc, uplift = promo.get((ds, sid, pid), (0.0, 1.0))
                if disc > 0:
                    promo_days[(ds, sid)] = True
                demand = (p[4] * store_info[sid][4] * WEEKDAY_EFFECT[d.day_of_week]
                          * calendar_factor(d) * uplift)
                if sid == "S02" and _in_range(d, "2026-04-13", "2026-04-19"):  # 异常 A3
                    demand *= 0.60
                demand *= rng.lognormal(mean=-0.5 * 0.18 ** 2, sigma=0.18)
                demand = round(demand, 2)

                available = inv[key]
                sold = round(min(demand, available), 2)  # 库存不足 → 缺货，销量被截断
                unit_price = round(p[5] * price_mult, 2)
                cost = avg_cost[key]

                # 渠道拆分：门店 + 外卖（一天一个 SKU 可能有多行销售 → JOIN 时要小心重复计算）
                if sold > 0:
                    take_share = float(np.clip(rng.normal(0.20, 0.05), 0.05, 0.40))
                    q_take = round(sold * take_share, 2) if sold >= 1 else 0.0
                    q_store = round(sold - q_take, 2)
                    for ch, q in (("门店", q_store), ("外卖", q_take)):
                        if q <= 0:
                            continue
                        sale_n += 1
                        sales_rows.append((f"SA{sale_n:07d}", ds, sid, pid, ch, q, unit_price, disc,
                                           round(q * unit_price * (1 - disc), 2),
                                           round(q * cost, 2), int(disc > 0), 0))

                # 退货：少量顾客退货，鲜肉退回后不能再售 → 计入报损
                returned = 0.0
                if sold >= 1 and rng.random() < 0.004:
                    returned = round(float(rng.uniform(0.2, min(1.0, sold))), 2)
                    sale_n += 1
                    sales_rows.append((f"SA{sale_n:07d}", ds, sid, pid, "门店", -returned, unit_price, disc,
                                       round(-returned * unit_price * (1 - disc), 2),
                                       round(-returned * cost, 2), int(disc > 0), 1))

                net_sold = round(sold - returned, 2)
                inv[key] = round(available - sold, 2)

                # ---- (d) 报损：剩余库存按变质率损耗 ----
                spoil = p[7]
                if sid == "S03" and p[2] != "冷冻" and p[2] != "加工品" \
                        and _in_range(d, "2026-01-10", "2026-01-23"):  # 异常 A2
                    spoil *= 3.5
                spoil_qty = round(inv[key] * spoil * float(rng.uniform(0.7, 1.3)), 2)
                spoil_qty = min(spoil_qty, inv[key])
                inv[key] = round(inv[key] - spoil_qty, 2)
                waste = round(spoil_qty + returned, 2)
                if waste > 0:
                    waste_cost_rows.append((ds, sid, round(waste * cost, 2)))

                # ---- (e) 月末盘点差异 ----
                adj = 0.0
                if is_month_end:
                    adj = round(float(rng.normal(0, 0.15)), 2)
                    adj = max(adj, -inv[key])
                    inv[key] = round(inv[key] + adj, 2)

                closing = inv[key]
                inv_rows.append((ds, sid, pid, opening, received[key], net_sold,
                                 t_in[key], t_out[key], waste, adj, closing))

                # ---- (f) 下单：补货到“明天计划需求 × 覆盖天数”，明天到货 ----
                if i + 1 < len(dates):
                    target = planned_demand(dates[i + 1], sid, pid) * COVER_DAYS[p[2]]
                    q = round(max(0.0, target - closing) * 2) / 2  # 按 0.5kg 取整
                    pending[key] = q if q >= 1 else 0.0

    sales_df = pd.DataFrame(sales_rows, columns=[
        "sale_id", "date", "store_id", "product_id", "channel", "quantity", "unit_price",
        "discount_rate", "net_revenue", "cogs", "promotion_flag", "is_return"])
    purchases_df = pd.DataFrame(purchase_rows, columns=[
        "purchase_id", "date", "store_id", "product_id", "quantity", "unit_cost",
        "purchase_cost", "supplier_alias"])
    inventory_df = pd.DataFrame(inv_rows, columns=[
        "date", "store_id", "product_id", "opening_qty", "received_qty", "sold_qty",
        "transfer_in_qty", "transfer_out_qty", "waste_qty", "other_adjustment", "closing_qty"])

    expenses_df = _build_expenses(rng, dates, sales_df, waste_cost_rows, promo_days)

    return dict(stores=stores_df, products=products_df, sales=sales_df,
                purchases=purchases_df, expenses=expenses_df,
                inventory_daily=inventory_df, holidays=holidays_df)


def _build_expenses(rng, dates, sales_df, waste_cost_rows, promo_days) -> pd.DataFrame:
    """费用：房租（月初）、人工（月末，固定+提成）、水电（月末）、营销（促销日）、库存报损（每日）。"""
    rows = []
    month_rev = (sales_df.assign(month=sales_df["date"].str[:7])
                 .groupby(["store_id", "month"])["net_revenue"].sum())
    for sid, _, _, _, _, rent in STORES:
        for month_start in pd.date_range(dates[0], dates[-1], freq="MS"):
            m = month_start.strftime("%Y-%m")
            month_end = (month_start + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d")
            rows.append((month_start.strftime("%Y-%m-%d"), sid, "房租", float(rent)))
            fixed_labor = 20000.0
            if sid == "S05" and m >= "2026-05":            # 异常 A5
                fixed_labor *= 1.30
            labor = fixed_labor + 0.04 * month_rev.get((sid, m), 0.0)
            rows.append((month_end, sid, "人工", round(labor, 2)))
            summer = 1.3 if month_start.month in (6, 7, 8, 9) else 1.0  # 夏季冷链电费更高
            util = 4000 * summer * float(rng.uniform(0.9, 1.1))
            rows.append((month_end, sid, "水电", round(util, 2)))
    for (ds, sid) in sorted(promo_days):
        rows.append((ds, sid, "营销", round(float(rng.uniform(150, 250)), 2)))
    waste = pd.DataFrame(waste_cost_rows, columns=["date", "store_id", "amount"]) \
        .groupby(["date", "store_id"], as_index=False)["amount"].sum()
    for r in waste.itertuples(index=False):
        rows.append((r.date, r.store_id, "库存报损", round(r.amount, 2)))

    df = pd.DataFrame(rows, columns=["date", "store_id", "category", "amount"])
    df = df.sort_values(["date", "store_id", "category"]).reset_index(drop=True)
    df.insert(0, "expense_id", [f"EX{i + 1:07d}" for i in range(len(df))])
    return df


def add_dirty_records(tables: dict[str, pd.DataFrame], seed: int) -> tuple[dict, pd.DataFrame]:
    """模拟真实导出常见问题，供 clean_data.py 处理。返回 (脏表, 注入问题清单)。"""
    rng = np.random.default_rng(seed + 1)
    t = {k: v.copy() for k, v in tables.items()}
    issues = []

    s = t["sales"]
    dup = s.sample(25, random_state=seed)
    s = pd.concat([s, dup], ignore_index=True)
    issues.append(("sales", "完全重复行", 25))
    idx = s.sample(frac=0.01, random_state=seed + 2).index
    s.loc[idx, "date"] = s.loc[idx, "date"].str.replace("-", "/")
    issues.append(("sales", "日期格式为 YYYY/MM/DD", len(idx)))
    idx2 = s.sample(frac=0.005, random_state=seed + 3).index
    s.loc[idx2, "store_id"] = " " + s.loc[idx2, "store_id"].str.lower() + " "
    issues.append(("sales", "门店ID 小写/含空格", len(idx2)))
    t["sales"] = s

    p = t["products"]
    p.loc[p["product_id"].isin(["P04", "P08"]), "unit"] = "公斤"
    issues.append(("products", "单位写成“公斤”", 2))

    e = t["expenses"]
    miss = e[e["category"] == "营销"].sample(3, random_state=seed).index
    e.loc[miss, "amount"] = np.nan
    issues.append(("expenses", "金额缺失", 3))
    t["expenses"] = e

    return t, pd.DataFrame(issues, columns=["table", "issue", "rows"])


def main(out_dir: Path = config.SYNTHETIC_EXPORT_DIR, seed: int = config.SEED) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tables = generate(seed=seed)
    dirty, issues = add_dirty_records(tables, seed)
    for name, df in dirty.items():
        df.to_csv(out_dir / f"{name}.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(ANOMALIES).to_csv(out_dir.parent / "injected_anomalies.csv",
                                   index=False, encoding="utf-8-sig")
    issues.to_csv(out_dir.parent / "injected_data_issues.csv", index=False, encoding="utf-8-sig")
    print(f"[generate] 模拟数据已生成（SEED={seed}）→ {out_dir}")
    for name, df in dirty.items():
        print(f"  {name:<16} {len(df):>7,} 行")


if __name__ == "__main__":
    main()
