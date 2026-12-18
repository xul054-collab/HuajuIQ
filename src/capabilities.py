"""有什么数据，就分析什么：检查数据库里有哪些数据，判断每个分析功能能不能用。

数据分三大类：财务数据、门店数据、供应链数据。每个分析功能声明自己需要哪些数据，
满足任意一组需求就“可用”，否则提示“缺少什么”。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

# 数据集：key, 大类, 名称, 表, 日期字段, 额外条件
DATASETS = {
    "sim": [
        ("sales", "门店数据", "销售明细", "sales", "date", ""),
        ("store_info", "门店数据", "门店信息", "stores", None, ""),
        ("expenses", "财务数据", "经营费用", "expenses", "date", ""),
        ("purchases", "供应链数据", "采购入库", "purchases", "date", ""),
        ("inventory", "供应链数据", "每日库存", "inventory_daily", "date", ""),
    ],
    "real": [
        ("sales", "门店数据", "收银销售流水", "pos_sales", "business_date", ""),
        ("member", "门店数据", "会员消费", "member_sales", "month", ""),
        ("store_info", "门店数据", "门店信息（面积/租金/开业时间）", "stores", None, "WHERE area_m2 IS NOT NULL"),
        ("pnl", "财务数据", "直营门店月度损益表", "store_pnl_monthly", "month", ""),
        ("inventory", "供应链数据", "门店月度库存与成本", "store_inventory_monthly", "month", ""),
        ("wholesale", "供应链数据", "总部批发销售与出库成本", "wholesale_sales", "doc_date", ""),
    ],
}

# 门店数（聚类至少需要 8 家门店）
STORE_COUNT_SQL = {"sim": "SELECT COUNT(DISTINCT store_id) FROM sales",
                   "real": "SELECT COUNT(DISTINCT store_id) FROM pos_sales"}
MIN_STORES = {"门店分群": 8}

# 分析功能：名称, 所在页面, 需要的数据（任意一组满足即可）, 最少天数, 状态
MODULES = [
    ("门店利润分析", "门店分析", [{"pnl"}, {"sales", "expenses"}], 0, "已上线"),
    ("销售趋势与品类结构", "经营概览 / 商品与品类", [{"sales"}], 0, "已上线"),
    ("销量预测（未来 7 天）", "预测与分类", [{"sales"}], 60, "已上线"),
    ("商品 ABC-XYZ 分类", "预测与分类", [{"sales"}], 28, "已上线"),
    ("门店分群", "预测与分类", [{"sales"}], 28, "已上线"),
    ("会员分层", "预测与分类", [{"member"}], 0, "已上线"),
    ("库存与损耗分析", "商品与品类 / 对账", [{"inventory"}], 0, "已上线"),
    ("加盟批发分析", "经营概览 / 门店分析", [{"wholesale"}], 0, "已上线"),
    ("多系统收入对账", "对账与数据质量", [{"sales", "pnl"}], 0, "已上线"),
    ("经营异常检测", "异常预警", [{"sales"}], 28, "已上线"),
    ("采购与备货建议", "（开发中）", [{"sales", "inventory", "purchases"}, {"sales", "inventory", "wholesale"}], 28, "开发中"),
    ("AI 经营助手", "AI 助手", [{"sales"}, {"pnl"}], 0, "已上线"),
    ("SQL 业务分析（星型模型，支持 PostgreSQL）", "SQL 分析", [{"sales"}], 0, "已上线"),
    ("Power BI 数据导出", "SQL 分析", [{"sales"}], 0, "已上线"),
    ("按岗位的月度历史报告", "历史报告", [{"sales"}, {"pnl"}], 0, "已上线"),
]


def _scan(db: Path, kind: str) -> pd.DataFrame:
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    rows = []
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for key, group, name, table, date_col, where in DATASETS[kind]:
            if table not in tables:
                rows.append((key, group, name, 0, None, None, 0))
                continue
            n = con.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()[0]
            lo = hi = None
            days = 0
            if date_col and n:
                lo, hi = con.execute(f"SELECT MIN({date_col}), MAX({date_col}) FROM {table}").fetchone()
                if len(str(lo)) == 7:                                   # 月度数据：YYYY-MM
                    days = (pd.Period(hi, "M") - pd.Period(lo, "M")).n * 30 + 30
                else:
                    days = (pd.Timestamp(hi) - pd.Timestamp(lo)).days + 1
            rows.append((key, group, name, n, lo, hi, days))
        try:
            n_stores = con.execute(STORE_COUNT_SQL[kind]).fetchone()[0]
        except sqlite3.OperationalError:
            n_stores = 0
    finally:
        con.close()
    df = pd.DataFrame(rows, columns=["key", "大类", "数据", "记录数", "开始", "结束", "覆盖天数"])
    df.attrs["n_stores"] = n_stores
    return df


def assess(db: Path, kind: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """返回 (数据清单, 功能清单)。kind = 'sim' 或 'real'。"""
    ds = _scan(db, kind)
    have = set(ds.loc[ds["记录数"] > 0, "key"])
    days = dict(zip(ds["key"], ds["覆盖天数"]))
    names = dict(zip(ds["key"], ds["数据"]))
    all_names = {k: n for kind_ in DATASETS for k, _, n, *_ in DATASETS[kind_]}
    rows = []
    for name, page, needs, min_days, stage in MODULES:
        ok = [s for s in needs if s <= have]
        if ok:
            short = min(days.get(k, 0) for k in ok[0])
            if min_days and short < min_days:
                status, note = "数据不足", f"需要至少 {min_days} 天数据，目前 {short} 天"
            elif name in MIN_STORES and ds.attrs.get("n_stores", 0) < MIN_STORES[name]:
                status, note = "数据不足", f"需要至少 {MIN_STORES[name]} 家门店，目前 {ds.attrs.get('n_stores', 0)} 家"
            elif stage == "开发中":
                status, note = "开发中", "数据已具备，功能开发中"
            else:
                status, note = "可用", "使用：" + "、".join(names[k] for k in ok[0])
        else:
            missing = min((s - have for s in needs), key=len)
            status = "开发中" if stage == "开发中" else "缺少数据"
            note = "缺少：" + "、".join(names.get(k, all_names.get(k, k)) for k in sorted(missing))
        rows.append((name, page, status, note))
    out = ds.drop(columns=["key"])
    out.attrs = ds.attrs
    return out, pd.DataFrame(rows, columns=["分析功能", "页面", "状态", "说明"])
