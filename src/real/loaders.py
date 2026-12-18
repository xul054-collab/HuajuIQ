"""读取公司系统导出的 Excel，转换成标准化的 DataFrame。

每个 load_* 函数只负责一种文件，输出统一的英文字段名。
隐私原则：读取时就丢弃个人信息（会员姓名、手机号、员工/经手人姓名、工资、加盟商个人姓名），
这些字段从不进入数据库。
"""
from __future__ import annotations

import hashlib
import re
import warnings
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

from src.real.stores import match_direct, store_core

JIN_TO_KG = 0.5   # 1 斤 = 0.5 kg

# 收银系统导出的 Excel 没有样式信息，openpyxl 会提示一句；不影响数据，屏蔽掉
warnings.filterwarnings("ignore", message="Workbook contains no default style")


# ---------------------------------------------------------------------------
# 通用：流式读取 Excel（大文件也不会占满内存）
# ---------------------------------------------------------------------------
def read_rows(path: Path, sheet: str | int = 0, max_col: int | None = None) -> list[list]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[sheet] if isinstance(sheet, int) else wb[sheet]
        ws.reset_dimensions()   # 部分系统导出的文件记录的尺寸不对，需要重新计算
        return [list(r) for r in ws.iter_rows(values_only=True, max_col=max_col)]
    finally:
        wb.close()


def sheet_names(path: Path) -> list[str]:
    wb = openpyxl.load_workbook(path, read_only=True)
    try:
        return wb.sheetnames
    finally:
        wb.close()


def rows_to_frame(rows: list[list], header_key: str, scan: int = 20) -> pd.DataFrame:
    """在前 scan 行里找到包含 header_key 的表头行，把它下面的行变成 DataFrame。"""
    for i, r in enumerate(rows[:scan]):
        if header_key in [str(v).strip() if v is not None else "" for v in r]:
            header = [str(v).strip() if v is not None else f"_col{j}" for j, v in enumerate(r)]
            body = [r + [None] * (len(header) - len(r)) for r in rows[i + 1:]]
            df = pd.DataFrame([b[:len(header)] for b in body], columns=header)
            return df.dropna(how="all")
    raise ValueError(f"找不到表头“{header_key}”")


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.replace({"#DIV/0!": np.nan, "#REF!": np.nan, "#N/A": np.nan, "": np.nan}),
                         errors="coerce")


def _strip_code(s: pd.Series) -> pd.Series:
    """'13-斤' → '斤'；'11-牛肉产品' → '牛肉产品'"""
    return s.astype(str).str.replace(r"^[A-Za-z0-9]+-", "", regex=True).str.strip()


def file_md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def month_from_name(name: str) -> str | None:
    """从文件名或标题里提取月份：'2026-06-01'、'2026.6月' → '2026-06'"""
    m = re.search(r"(20\d{2})[-.年](\d{1,2})", name)
    return f"{m.group(1)}-{int(m.group(2)):02d}" if m else None


# ---------------------------------------------------------------------------
# 1. 收银系统销售明细（逐行商品流水）
# ---------------------------------------------------------------------------
def load_pos_sales(path: Path) -> pd.DataFrame:
    df = rows_to_frame(read_rows(path), "交易流水号")
    out = pd.DataFrame({
        "store_name": df["门店名称"].astype(str).str.strip(),
        "business_date": pd.to_datetime(df["营业日期"]).dt.strftime("%Y-%m-%d"),
        "ticket_no": df["交易流水号"].astype(str),
        "product_code": df["商品编号"].astype(str),
        "product_name": df["商品名称"].astype(str).str.strip(),
        "category": _strip_code(df["小类名称"]),
        "department": _strip_code(df["大类名称"]),
        "unit_raw": _strip_code(df["单位"]),
        "qty_raw": _num(df["数量"]),
        "list_price": _num(df["原价"]),
        "gross_amount": _num(df["原金额"]),
        "net_amount": _num(df["商品金额"]),
        "table_type": df["餐台/餐牌"].astype(str),
        "flag_gift": df["赠送"].notna() & (df["赠送"].astype(str).str.strip() != ""),
        "flag_special": df["特价"].notna() & (df["特价"].astype(str).str.strip() != ""),
        "flag_combo": df["套餐"].notna() & (df["套餐"].astype(str).str.strip() != ""),
    })
    out["discount_amount"] = (out["gross_amount"] - out["net_amount"]).round(2)
    # 流水号只在门店内唯一 → 订单键 = 门店 + 流水号
    out["ticket_key"] = out["store_name"] + "|" + out["ticket_no"]
    # 称重商品统一成 kg；按份/个计的商品不换算
    out["qty_kg"] = np.where(out["unit_raw"] == "斤", out["qty_raw"] * JIN_TO_KG,
                             np.where(out["unit_raw"].str.upper() == "KG", out["qty_raw"], np.nan))
    out["channel"] = np.where(out["department"].str.contains("外卖") | (out["table_type"] == "外卖餐台"),
                              "外卖", "门店")
    out["is_refund"] = out["qty_raw"] < 0
    out["is_groupbuy"] = out["category"].str.contains("团购")
    # 注意：完全相同的行不能删除！按个/份卖的商品每扫一件就记一行，这些都是真实交易。
    out["line_no"] = out.groupby("ticket_key").cumcount() + 1
    return out.drop(columns=["ticket_no"])


# ---------------------------------------------------------------------------
# 2. 会员消费商品明细（读取时丢弃姓名和手机号，会员编号做不可逆哈希）
# ---------------------------------------------------------------------------
def load_member_sales(path: Path, salt: str) -> pd.DataFrame:
    rows = read_rows(path)
    month = month_from_name(str(rows[0][0]) if rows and rows[0] else "") or month_from_name(path.name)
    df = rows_to_frame(rows, "会员姓名")
    code = df["会员姓名"].astype(str).str.split("-").str[0]
    member_key = code.map(lambda c: hashlib.sha256((salt + c).encode()).hexdigest()[:12])
    return pd.DataFrame({
        "member_key": member_key,
        "month": month,
        "store_name": df["消费门店"].astype(str).str.replace(r"^\d+-", "", regex=True),
        "card_type": _strip_code(df["卡类型"]),
        "member_level": _strip_code(df["会员等级"]),
        "category": _strip_code(df["商品小类"]),
        "product_name": _strip_code(df["商品名称"]),
        "qty_raw": _num(df["数量"]),
        "gross_amount": _num(df["原金额"]),
        "net_amount": _num(df["商品金额"]),
    })  # 会员姓名、手机号码 两列到此为止，不会输出


# ---------------------------------------------------------------------------
# 3. ERP 销货单（总部 → 加盟商 的批发收入）+ 销售出库单（对应成本）
# ---------------------------------------------------------------------------
def _erp_customer_store(name: pd.Series) -> pd.Series:
    """客户字段形如 '某某（门店名）'，只保留括号里的门店名，丢掉个人姓名。"""
    core = name.astype(str).map(store_core)
    has_bracket = name.astype(str).str.contains(r"[（(]")
    return pd.Series(np.where(has_bracket, core, ""), index=name.index)


def load_erp_sales(path: Path) -> pd.DataFrame:
    df = rows_to_frame(read_rows(path), "单据编号")
    df = df[df["单据日期"].astype(str).str.match(r"\d{4}-\d{2}-\d{2}")]
    return pd.DataFrame({
        "doc_no": df["单据编号"].astype(str),
        "doc_date": df["单据日期"].astype(str).str[:10],
        "customer_code": df["客户编码"].astype(str),
        "customer_store_core": _erp_customer_store(df["客户"]),
        "item_code": df["存货编码"].astype(str),
        "item_name": df["存货"].astype(str),
        "spec": df["规格型号"].astype(str),
        "sales_unit": df["销售单位"].astype(str),
        "qty": _num(df["数量"]),
        "amount_incl_tax": _num(df["含税金额"]),
    })


def load_erp_outbound(path: Path) -> pd.DataFrame:
    df = rows_to_frame(read_rows(path), "来源单号")
    df = df[df["单据日期"].astype(str).str.match(r"\d{4}-\d{2}-\d{2}")]
    return pd.DataFrame({
        "source_doc_no": df["来源单号"].astype(str),
        "doc_date": df["单据日期"].astype(str).str[:10],
        "biz_type": df["业务类型"].astype(str),
        "customer_code": df["客户编码"].astype(str),
        "customer_store_core": _erp_customer_store(df["客户"]),
        "item_code": df["存货编码"].astype(str),
        "qty": _num(df["数量"]),
        "cost_amount": _num(df["成本金额"]),
        "sales_amount_incl_tax": _num(df["含税销售金额"]),
    })  # 经手人、制单人、审核人 不读取


# ---------------------------------------------------------------------------
# 4. 直营门店经营报表（月度损益，一个 sheet 一个月）
# ---------------------------------------------------------------------------
SKIP_ITEMS = {"毛利率", "类别", "None", ""}


def load_store_pnl(path: Path, year: int) -> pd.DataFrame:
    records = []
    for sheet in sheet_names(path):
        m = re.match(r"(\d{1,2})月", sheet)
        if not m:
            continue
        month = f"{year}-{int(m.group(1)):02d}"
        rows = read_rows(path, sheet, max_col=40)
        header = [str(v).strip() if v is not None else "" for v in rows[0]]
        store_cols = [(j, h) for j, h in enumerate(header) if match_direct(h)]
        note_col = header.index("备注") if "备注" in header else None
        level1 = ""
        for r in rows[1:]:
            a = str(r[0]).strip() if r[0] is not None else ""
            b = str(r[1]).strip() if len(r) > 1 and r[1] is not None else ""
            if a:
                level1 = a
            item = b or a
            if item in SKIP_ITEMS or item in ("总计",) or (len(r) > 2 and r[2] in ("总计",)):
                continue
            note = str(r[note_col]).strip() if note_col is not None and note_col < len(r) and r[note_col] else ""
            for j, h in store_cols:
                v = r[j] if j < len(r) else None
                val = pd.to_numeric(v, errors="coerce")
                if pd.isna(val):
                    continue
                records.append((match_direct(h), month, level1, item, float(val), note))
    return pd.DataFrame(records, columns=["store_id", "month", "section", "line_item", "amount", "note"])


# ---------------------------------------------------------------------------
# 5. 成本直营门店（月度库存与成本汇总）
# ---------------------------------------------------------------------------
def _inventory_month(path: Path) -> str | None:
    """月份优先取文件名（如 “2026.6月…”）；文件名里没有时，取“门店盘点表”里最常见的盘点月份。"""
    m = month_from_name(path.name)
    if m:
        return m
    if "门店盘点表" in sheet_names(path):
        rows = read_rows(path, "门店盘点表", max_col=2)
        dates = pd.to_datetime(pd.Series([r[0] for r in rows[1:] if r and r[0] is not None]), errors="coerce")
        if dates.notna().any():
            return dates.dt.strftime("%Y-%m").mode().iloc[0]
    return None


def load_inventory_summary(path: Path) -> pd.DataFrame:
    month = _inventory_month(path)
    rows = read_rows(path, "汇总", max_col=20)
    out = []
    for r in rows[1:]:
        name = str(r[0]).strip() if r[0] else ""
        if not (name.endswith("商品") or name.endswith("日杂")):
            if name in ("办公室", "合计"):
                break
            continue
        kind = "商品" if name.endswith("商品") else "日杂"
        sid = match_direct(name)
        v = [pd.to_numeric(x, errors="coerce") for x in (r + [None] * 20)[:17]]
        out.append(dict(store_id=sid, month=month, kind=kind,
                        opening_amount=v[1], inbound_amount=v[2], outbound_cost=v[3],
                        transfer_out=v[4], transfer_in=v[5], count_amount=v[6],
                        gift_amount=v[8], tasting_amount=v[9], waste_amount=v[10],
                        reported_revenue=v[13] if kind == "商品" else np.nan,
                        reported_cost=v[14] if kind == "商品" else np.nan))
    return pd.DataFrame(out)


# ---------------------------------------------------------------------------
# 6. 门店信息（只保留开业时间、面积、租金、状态；工资等个人信息不读取）
# ---------------------------------------------------------------------------
def _first_date(s) -> str | None:
    m = re.search(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", str(s))
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def load_store_info(path: Path) -> pd.DataFrame:
    df = rows_to_frame(read_rows(path, max_col=16), "门店名称")
    df = df[df["门店名称"].notna() & (df["门店名称"].astype(str).str.strip() != "")]
    return pd.DataFrame({
        "store_name": df["门店名称"].astype(str).str.strip(),
        "region": df["地区"].astype(str).str.strip(),
        "trial_open_date": df["试营业时间"].map(_first_date),
        "status": df["营业状态"].astype(str).str.strip(),
        "area_m2": pd.to_numeric(df["门店面积(m²)"].astype(str).str.extract(r"([\d.]+)")[0], errors="coerce"),
        "annual_rent": _num(df["门店租金（元/年）"]),
    })
