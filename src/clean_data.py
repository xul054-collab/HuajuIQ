"""清洗与验证：原始导出 CSV → 标准化数据 + 数据质量报告。

运行：python -m src.clean_data

规则（对应说明书第 3 节）：
1. 统一日期格式 YYYY-MM-DD、门店/商品 ID 去空格并大写、单位统一为 kg；
2. 删除完全重复行；同一主键对应不同内容 → 报错，不静默保留；
3. 缺失值不用 0 填充：必填字段缺失的行隔离到 outputs/quarantine/，并在报告中列出；
4. 检查外键、日期范围、数值合理性；
5. 库存对账：期初 + 入库 - 销售 + 调入 - 调出 - 报损 + 其他调整 = 期末；
   同时检查库存表 sold_qty 与销售明细汇总一致、received_qty 与采购明细一致。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

import config

TABLES = ["stores", "products", "sales", "purchases", "expenses", "inventory_daily", "holidays"]
PRIMARY_KEYS = {
    "stores": ["store_id"], "products": ["product_id"], "sales": ["sale_id"],
    "purchases": ["purchase_id"], "expenses": ["expense_id"],
    "inventory_daily": ["date", "store_id", "product_id"], "holidays": ["date"],
}
REQUIRED = {
    "sales": ["sale_id", "date", "store_id", "product_id", "quantity", "net_revenue", "cogs"],
    "purchases": ["purchase_id", "date", "store_id", "product_id", "quantity", "unit_cost"],
    "expenses": ["expense_id", "date", "store_id", "category", "amount"],
}
UNIT_MAP = {"公斤": "kg", "千克": "kg", "KG": "kg", "Kg": "kg", "kg": "kg"}
TOL = 0.011  # 数量对账容差（kg），覆盖两位小数的四舍五入误差


@dataclass
class QualityReport:
    checks: list = field(default_factory=list)  # (类别, 检查项, 结果, 说明)
    fixes: list = field(default_factory=list)   # (表, 处理, 行数)

    def check(self, category: str, name: str, passed: bool, detail: str = "") -> None:
        self.checks.append((category, name, "通过" if passed else "未通过", detail))

    def fix(self, table: str, action: str, n: int) -> None:
        if n:
            self.fixes.append((table, action, n))

    @property
    def all_passed(self) -> bool:
        return all(c[2] == "通过" for c in self.checks)

    def to_markdown(self) -> str:
        lines = ["# 数据质量报告", "", f"- 数据来源：**{config.DATA_SOURCE}**（模拟数据，不代表真实企业经营）",
                 f"- 总体结果：**{'全部通过' if self.all_passed else '存在未通过项'}**", "",
                 "## 清洗处理", "", "| 表 | 处理 | 行数 |", "|---|---|---|"]
        lines += [f"| {t} | {a} | {n} |" for t, a, n in self.fixes] or ["| - | 无 | 0 |"]
        lines += ["", "## 验证检查", "", "| 类别 | 检查项 | 结果 | 说明 |", "|---|---|---|---|"]
        lines += [f"| {c} | {n} | {r} | {d} |" for c, n, r, d in self.checks]
        return "\n".join(lines) + "\n"


def _norm_id(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.upper()


def _norm_date(s: pd.Series) -> pd.Series:
    """多种日期写法 → YYYY-MM-DD；无法解析的变成 NaT（后续会被隔离）。"""
    parsed = pd.to_datetime(s.astype(str).str.strip().str.replace("/", "-", regex=False),
                            format="%Y-%m-%d", errors="coerce")
    return parsed.dt.strftime("%Y-%m-%d")


def load_raw(src_dir: Path) -> dict[str, pd.DataFrame]:
    return {t: pd.read_csv(Path(src_dir) / f"{t}.csv", encoding="utf-8-sig") for t in TABLES}


def clean(raw: dict[str, pd.DataFrame], report: QualityReport) -> tuple[dict, dict]:
    """返回 (清洗后的表, 被隔离的问题行)。"""
    t = {k: v.copy() for k, v in raw.items()}
    quarantine = {}

    # ---- 标准化 ID、日期、单位 ----
    for name, df in t.items():
        for col in ("store_id", "product_id"):
            if col in df.columns:
                before = df[col].astype(str)
                df[col] = _norm_id(df[col])
                report.fix(name, f"{col} 去空格/统一大写", int((before != df[col]).sum()))
        if "date" in df.columns:
            before = df["date"].astype(str)
            df["date"] = _norm_date(df["date"])
            report.fix(name, "日期统一为 YYYY-MM-DD", int((before != df["date"]).sum()))
    p = t["products"]
    before = p["unit"].copy()
    p["unit"] = p["unit"].map(lambda u: UNIT_MAP.get(str(u).strip(), u))
    report.fix("products", "单位统一为 kg", int((before != p["unit"]).sum()))

    # ---- 删除完全重复行 ----
    for name, df in t.items():
        n = len(df)
        t[name] = df.drop_duplicates().reset_index(drop=True)
        report.fix(name, "删除完全重复行", n - len(t[name]))

    # ---- 必填字段缺失 → 隔离（不填 0）----
    for name, cols in REQUIRED.items():
        df = t[name]
        bad = df[cols].isna().any(axis=1)
        if bad.any():
            quarantine[name] = df[bad]
            t[name] = df[~bad].reset_index(drop=True)
            report.fix(name, "必填字段缺失 → 隔离（未用 0 填充）", int(bad.sum()))
    return t, quarantine


def validate(t: dict[str, pd.DataFrame], report: QualityReport,
             start: str = config.START_DATE, end: str = config.END_DATE) -> None:
    # 1) 主键唯一
    for name, keys in PRIMARY_KEYS.items():
        dup = int(t[name].duplicated(subset=keys).sum())
        report.check("主键", f"{name} 主键唯一", dup == 0, f"重复 {dup} 个")

    # 2) 外键
    stores, products = set(t["stores"]["store_id"]), set(t["products"]["product_id"])
    for name in ("sales", "purchases", "expenses", "inventory_daily"):
        df = t[name]
        bad = int((~df["store_id"].isin(stores)).sum())
        if "product_id" in df.columns:
            bad += int((~df["product_id"].isin(products)).sum())
        report.check("外键", f"{name} 门店/商品存在于主数据", bad == 0, f"无效 {bad} 行")

    # 3) 日期范围
    for name in ("sales", "purchases", "expenses", "inventory_daily", "holidays"):
        d = t[name]["date"]
        bad = int((d.isna() | (d < start) | (d > end)).sum())
        report.check("日期", f"{name} 日期在 {start}~{end}", bad == 0, f"越界/无法解析 {bad} 行")

    # 4) 数值合理性
    s = t["sales"]
    report.check("数值", "products 单位均为 kg", bool((t["products"]["unit"] == "kg").all()))
    report.check("数值", "sales 退货标记与数量符号一致",
                 bool((((s["is_return"] == 1) & (s["quantity"] < 0)) |
                       ((s["is_return"] == 0) & (s["quantity"] > 0))).all()))
    expected = (s["quantity"] * s["unit_price"] * (1 - s["discount_rate"])).round(2)
    bad = int(((s["net_revenue"] - expected).abs() > 0.02).sum())
    report.check("数值", "sales 净销售额 = 数量×单价×(1-折扣)", bad == 0, f"不一致 {bad} 行")
    report.check("数值", "expenses 金额非负", bool((t["expenses"]["amount"] >= 0).all()))
    report.check("数值", "purchases 数量与单价为正",
                 bool(((t["purchases"]["quantity"] > 0) & (t["purchases"]["unit_cost"] > 0)).all()))

    # 5) 库存对账
    inv = t["inventory_daily"]
    calc = (inv["opening_qty"] + inv["received_qty"] - inv["sold_qty"] + inv["transfer_in_qty"]
            - inv["transfer_out_qty"] - inv["waste_qty"] + inv["other_adjustment"])
    diff = (calc - inv["closing_qty"]).abs()
    report.check("库存", "库存恒等式成立", bool((diff <= TOL).all()),
                 f"不平 {int((diff > TOL).sum())} 行，最大差异 {diff.max():.3f} kg")
    report.check("库存", "期末库存非负", bool((inv["closing_qty"] >= -TOL).all()))

    key = ["date", "store_id", "product_id"]
    sold = s.groupby(key, as_index=False)["quantity"].sum()
    m = inv[key + ["sold_qty"]].merge(sold, on=key, how="left").fillna({"quantity": 0.0})
    bad = int(((m["sold_qty"] - m["quantity"]).abs() > TOL).sum())
    report.check("库存", "库存 sold_qty = 销售明细净销量", bad == 0, f"不一致 {bad} 行")

    rec = t["purchases"].groupby(key, as_index=False)["quantity"].sum()
    m = inv[key + ["received_qty"]].merge(rec, on=key, how="left").fillna({"quantity": 0.0})
    bad = int(((m["received_qty"] - m["quantity"]).abs() > TOL).sum())
    report.check("库存", "库存 received_qty = 采购入库明细", bad == 0, f"不一致 {bad} 行")

    tr = inv.groupby("date")[["transfer_in_qty", "transfer_out_qty"]].sum()
    bad = int(((tr["transfer_in_qty"] - tr["transfer_out_qty"]).abs() > TOL).sum())
    report.check("库存", "每日调入总量 = 调出总量", bad == 0, f"不平 {bad} 天")

    # 6) 库存连续性：今天期初 = 昨天期末
    inv_sorted = inv.sort_values(key)
    prev_close = inv_sorted.groupby(["store_id", "product_id"])["closing_qty"].shift(1)
    gap = (inv_sorted["opening_qty"] - prev_close).abs().dropna()
    report.check("库存", "期初 = 前一日期末", bool((gap <= TOL).all()), f"不连续 {int((gap > TOL).sum())} 行")


def main(src_dir: Path = config.SYNTHETIC_EXPORT_DIR, out_dir: Path = config.PROCESSED_DIR,
         report_dir: Path = config.OUTPUT_DIR) -> QualityReport:
    out_dir, report_dir = Path(out_dir), Path(report_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)

    report = QualityReport()
    cleaned, quarantine = clean(load_raw(src_dir), report)
    validate(cleaned, report)

    for name, df in cleaned.items():
        df.to_csv(out_dir / f"{name}.csv", index=False, encoding="utf-8-sig")
    if quarantine:
        qdir = report_dir / "quarantine"
        qdir.mkdir(exist_ok=True)
        for name, df in quarantine.items():
            df.to_csv(qdir / f"{name}_quarantine.csv", index=False, encoding="utf-8-sig")
    (report_dir / "data_quality_report.md").write_text(report.to_markdown(), encoding="utf-8")

    passed = sum(c[2] == "通过" for c in report.checks)
    print(f"[clean] 检查 {passed}/{len(report.checks)} 项通过 → {report_dir / 'data_quality_report.md'}")
    for t_, a, n in report.fixes:
        print(f"  修正 {t_:<16} {a}：{n} 行")
    if not report.all_passed:
        for c in report.checks:
            if c[2] != "通过":
                print(f"  [未通过] {c[1]}：{c[3]}")
    return report


if __name__ == "__main__":
    main()
