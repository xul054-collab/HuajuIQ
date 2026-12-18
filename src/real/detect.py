"""按文件内容识别数据类型（文件名怎么起都可以）。

做法：只读每个 Excel 的工作表名称和前 15 行（大文件也很快），根据表头里的“标志性字段”判断类型。
"""
from __future__ import annotations

import re
from pathlib import Path

import openpyxl

TYPE_NAMES = {
    "pos": "收银销售流水", "member": "会员消费明细", "erp_sales": "ERP 销货单（批发收入）",
    "erp_outbound": "ERP 销售出库单（批发成本）", "pnl": "直营门店经营报表（月度损益）",
    "inventory": "门店月度库存与成本汇总", "store_info": "门店信息表",
}


def _head(ws, n: int = 15) -> set[str]:
    ws.reset_dimensions()
    words = set()
    for i, row in enumerate(ws.iter_rows(values_only=True, max_col=45)):
        if i >= n:
            break
        words |= {str(v).strip() for v in row if v is not None}
    return words


def detect_type(path: Path) -> tuple[str | None, str]:
    """返回 (类型, 说明)。无法识别时类型为 None。"""
    path = Path(path)
    if path.suffix.lower() != ".xlsx":
        return None, "目前只支持 .xlsx 格式（可以在 Excel 里“另存为 .xlsx”）"
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:  # 文件损坏、加密，或者不是真正的 xlsx
        return None, "这不是有效的 Excel（.xlsx）文件，可能已损坏或设置了密码"
    try:
        sheets = wb.sheetnames
        first = _head(wb.worksheets[0])
        if {"交易流水号", "商品金额"} <= first:
            return "pos", TYPE_NAMES["pos"]
        if {"会员姓名", "商品金额"} <= first:
            return "member", TYPE_NAMES["member"]
        if {"来源单号", "成本金额"} <= first:
            return "erp_outbound", TYPE_NAMES["erp_outbound"]
        if {"单据编号", "含税金额"} <= first:
            return "erp_sales", TYPE_NAMES["erp_sales"]
        if any(re.fullmatch(r"\d{1,2}月", s) for s in sheets) and "主营业务收入" in first:
            return "pnl", TYPE_NAMES["pnl"]
        if "汇总" in sheets and {"盘点金额", "期初金额"} <= _head(wb["汇总"], 3):
            return "inventory", TYPE_NAMES["inventory"]
        if "门店名称" in first and ({"营业状态", "试营业时间", "开业时间"} & first):
            return "store_info", TYPE_NAMES["store_info"]
        return None, "没有识别出数据类型（表头里没有找到已知的标志性字段）"
    finally:
        wb.close()
