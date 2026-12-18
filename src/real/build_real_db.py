"""真实数据流水线：data/raw/*.xlsx → 标准化 → huajuiq_real.db + 数据质量报告 + 对账报告。

运行：python -m src.real.build_real_db

- 按文件内容识别数据类型，文件名随意；同一文件的多个副本按内容校验码自动去重；
- 多个文件覆盖同一时间段时，以最新的文件为准（补传、重新导出都不会重复计算）；
- 大文件读取较慢，结果缓存到 data/processed/real/cache/，文件没变就直接用缓存；
- 所有个人信息在读取阶段就已丢弃（见 loaders.py）。
"""
from __future__ import annotations

import os
import secrets
import re
import sqlite3
import threading
from pathlib import Path

import numpy as np
import pandas as pd

import config
from src.real import loaders as L
from src.real.detect import TYPE_NAMES, detect_type
from src.real.reconcile import build_reconciliation, write_reports
from src.real import stores as S
from src.real.stores import best_match, match_direct, store_core


# ---------------------------------------------------------------------------
# 文件发现与缓存
# ---------------------------------------------------------------------------
def discover_files(raw_dir: Path) -> tuple[dict[str, list[Path]], list[tuple[str, str]]]:
    """扫描 data/raw/ 下所有 .xlsx（含子文件夹），按文件内容识别类型。
    返回 ({类型: [文件, …按修改时间从旧到新]}, [(未识别的文件名, 原因)])。内容完全相同的副本只算一次。"""
    found: dict[str, list[Path]] = {}
    skipped: list[tuple[str, str]] = []
    seen: set[str] = set()
    for p in sorted(Path(raw_dir).rglob("*.xlsx"), key=lambda x: x.stat().st_mtime):
        if p.name.startswith("~$"):                # Excel 打开文件时产生的临时文件
            continue
        md5 = L.file_md5(p)
        if md5 in seen:
            continue
        seen.add(md5)
        ftype, reason = detect_type(p)
        if ftype:
            found.setdefault(ftype, []).append(p)
        else:
            skipped.append((p.name, reason))
    return found, skipped


def latest_wins(frames: list[pd.DataFrame], period_col: str) -> tuple[pd.DataFrame, int]:
    """多个文件覆盖同一时间段时，以“最新的文件”为准（frames 按从旧到新排列）。
    返回 (合并结果, 被新文件替换掉的旧记录数)。这样重复上传、补传、重新导出都不会重复计算。"""
    frames = [f for f in frames if f is not None and len(f)]
    if not frames:
        return pd.DataFrame(), 0
    out, replaced = frames[0], 0
    for new in frames[1:]:
        covered = set(new[period_col].dropna().unique())
        mask = out[period_col].isin(covered)
        replaced += int(mask.sum())
        out = pd.concat([out[~mask], new], ignore_index=True)
    return out.reset_index(drop=True), replaced


def get_member_salt(raw_dir: Path) -> str:
    """会员哈希用的“盐”：优先读环境变量，否则在 data/raw/ 下生成并保存（不提交 Git）。"""
    if os.environ.get("HUAJUIQ_MEMBER_SALT"):
        return os.environ["HUAJUIQ_MEMBER_SALT"]
    f = Path(raw_dir) / ".member_salt"
    if not f.exists():
        f.write_text(secrets.token_hex(16), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


def cached(path: Path, cache_dir: Path, loader, *args) -> pd.DataFrame:
    """文件内容和直营门店登记表都没变 → 直接用上次的结果。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    c = cache_dir / f"{L.file_md5(path)}_{S.registry_fingerprint()}.pkl"
    if c.exists():
        return pd.read_pickle(c)
    print(f"  读取 {path.name} …")
    df = loader(path, *args)
    df.to_pickle(c)
    return df


# ---------------------------------------------------------------------------
# 门店登记表
# ---------------------------------------------------------------------------
def build_store_registry(pos_names, member_names, erp_cores, info: pd.DataFrame | None):
    """以收银系统的门店为基准，把其他系统的写法匹配过来。返回 (stores, 名称→ID 映射, 待人工核对清单)。"""
    review = []
    canon: dict[str, str] = {}            # 核心名 → store_id
    real_name: dict[str, str] = {}
    direct_seen = {}
    franchise_cores = []
    for n in sorted(set(pos_names)):
        sid = match_direct(n)
        core = store_core(n)
        if sid:
            canon[core] = sid
            direct_seen.setdefault(sid, n)
        else:
            franchise_cores.append((core, n))
    franchise_cores = sorted(set(franchise_cores))
    for i, (core, n) in enumerate(franchise_cores, start=1):
        canon[core] = f"F{i:03d}"
        real_name[f"F{i:03d}"] = n
    for sid, n in direct_seen.items():
        real_name[sid] = n

    def resolve(name: str, source: str) -> str | None:
        sid = match_direct(name)
        if sid:
            return sid
        core = store_core(name)
        if core in canon:
            return canon[core]
        hit, score = best_match(core, [c for c in canon if canon[c].startswith("F")])
        if hit:
            if score < 0.95:
                review.append((source, name, real_name.get(canon[hit], hit), round(score, 2), "已自动匹配，建议核对"))
            return canon[hit]
        if source == "ERP客户":
            # 只在 ERP 出现的加盟客户（例如新开的门店），单独登记为新门店
            new_id = f"F{sum(1 for v in canon.values() if v.startswith('F')) + 1:03d}"
            canon[core] = new_id
            real_name[new_id] = core
            review.append((source, name, f"新登记 {new_id}", round(score, 2), "收银系统中无此店，已单独登记"))
            return new_id
        review.append((source, name, "", round(score, 2), "未匹配"))
        return None

    mapping = {}
    for n in set(member_names):
        mapping[("member", n)] = resolve(n, "会员消费")
    for c in sorted(set(erp_cores)):
        if c:
            mapping[("erp", c)] = resolve(c, "ERP客户")

    rows = []
    for sid, n in sorted(real_name.items()):
        stype = "直营" if sid.startswith("D") else "加盟"
        alias = next((a for d, a, _ in S.DIRECT_STORES if d == sid), None) or f"加盟店{sid}"
        rows.append(dict(store_id=sid, alias=alias, store_type=stype, real_name=n,
                         region=None, trial_open_date=None, area_m2=None, annual_rent=None))
    stores = pd.DataFrame(rows)
    # 补充门店信息表的开业时间、面积、租金
    if info is not None and len(info):
        for r in info.itertuples(index=False):
            sid = resolve(r.store_name, "门店信息")
            if sid and sid in set(stores.store_id):
                idx = stores.index[stores.store_id == sid][0]
                for col in ("region", "trial_open_date", "area_m2", "annual_rent"):
                    stores.at[idx, col] = getattr(r, col)
    # 经营报表里出现但收银系统没有的直营店（例如已关店）
    for sid, alias, _ in S.DIRECT_STORES:
        if sid not in set(stores.store_id):
            stores = pd.concat([stores, pd.DataFrame([dict(store_id=sid, alias=alias, store_type="直营", real_name=alias,
                                                           region=None, trial_open_date=None, area_m2=None,
                                                           annual_rent=None)])], ignore_index=True)
    review_df = pd.DataFrame(review, columns=["来源", "原始名称", "匹配到", "相似度", "状态"]).drop_duplicates()
    return stores.sort_values("store_id").reset_index(drop=True), mapping, review_df


# ---------------------------------------------------------------------------
# 批发：先聚合到 单据+存货，再关联成本（避免一对多 JOIN 重复计算）
# ---------------------------------------------------------------------------
def build_wholesale(sales: pd.DataFrame, outbound: pd.DataFrame, store_lookup) -> pd.DataFrame:
    key = ["doc_no", "item_code"]
    s = (sales.groupby(key, as_index=False)
         .agg(doc_date=("doc_date", "first"), customer_code=("customer_code", "first"),
              customer_store_core=("customer_store_core", "first"), item_name=("item_name", "first"),
              spec=("spec", "first"), sales_unit=("sales_unit", "first"),
              qty=("qty", "sum"), amount_incl_tax=("amount_incl_tax", "sum")))
    if len(outbound):
        o = (outbound.rename(columns={"source_doc_no": "doc_no"})
             .groupby(key, as_index=False).agg(cost_amount=("cost_amount", "sum")))
    else:                                      # 只上传了销货单、没有出库单：成本留空
        o = pd.DataFrame(columns=key + ["cost_amount"])
    ws = s.merge(o, on=key, how="left")
    ws["store_id"] = ws["customer_store_core"].map(lambda c: store_lookup(c) if c else None)
    is_direct = ws["store_id"].fillna("").str.startswith("D")
    ws["customer_type"] = np.where(ws["customer_code"].str.startswith("1"), "加盟",
                                   np.where(is_direct, "直营", "关联方/其他"))
    ws.loc[ws["customer_type"] == "关联方/其他", "store_id"] = None
    return ws[["doc_no", "doc_date", "customer_type", "store_id", "item_code", "item_name", "spec",
               "sales_unit", "qty", "amount_incl_tax", "cost_amount"]]


def _infer_registry(registry: Path, files: dict) -> None:
    """没有直营门店登记表时，从经营报表表头（或收银流水）自动生成，并保存下来，之后保持不变。"""
    headers = []
    for p in files.get("pnl", []):
        for sheet in L.sheet_names(p):
            if re.match(r"\d{1,2}月", sheet):
                headers += [str(h).strip() for h in L.read_rows(p, sheet, max_col=40)[0] if h is not None]
    pos_names = []
    if not headers:
        for p in files["pos"]:
            pos_names += list(L.load_pos_sales(p)["store_name"].dropna().unique())
    rows = S.infer_registry(headers, pos_names)
    S.write_registry(registry, rows)
    print(f"[real] 没有直营门店登记表，已自动生成（{len(rows)} 家直营店）→ {registry}")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
_BUILD_LOCK = threading.Lock()   # 门店登记表是模块级变量：网站上多人同时上传时，一次只建一个库


def build(raw_dir: Path = config.REAL_RAW_DIR, db_path: Path = config.REAL_DB_PATH,
          processed_dir: Path = config.REAL_PROCESSED_DIR, out_dir: Path = config.REAL_OUTPUT_DIR) -> dict:
    with _BUILD_LOCK:
        return _build(raw_dir, db_path, processed_dir, out_dir)


def _build(raw_dir, db_path, processed_dir, out_dir) -> dict:
    raw_dir, db_path, processed_dir, out_dir = map(Path, (raw_dir, db_path, processed_dir, out_dir))
    files, skipped = discover_files(raw_dir)
    if not files.get("pos"):
        raise SystemExit(f"[real] {raw_dir} 里没有找到收银销售流水（目前系统以收银流水为基础）。")
    registry = raw_dir / "direct_stores.csv"
    if not registry.exists():
        _infer_registry(registry, files)
    S.load_registry(registry)
    cache = processed_dir / "cache"
    salt = get_member_salt(raw_dir)
    print("[real] 识别到：" + "，".join(f"{TYPE_NAMES[k]}×{len(v)}" for k, v in files.items()))
    for name, why in skipped:
        print(f"  跳过 {name}：{why}")

    def load_all(ftype, loader, *args):
        return [cached(p, cache, loader, *args) for p in files.get(ftype, [])]

    pos, pos_replaced = latest_wins(load_all("pos", L.load_pos_sales), "business_date")
    member, _ = latest_wins(load_all("member", L.load_member_sales, salt), "month")
    erp_s, _ = latest_wins(load_all("erp_sales", L.load_erp_sales), "doc_date")
    erp_o, _ = latest_wins(load_all("erp_outbound", L.load_erp_outbound), "doc_date")
    year = int(pos["business_date"].min()[:4])
    pnl, _ = latest_wins(load_all("pnl", L.load_store_pnl, year), "month")
    inv, _ = latest_wins(load_all("inventory", L.load_inventory_summary), "month")
    info_frames = load_all("store_info", L.load_store_info)
    info = info_frames[-1] if info_frames else None          # 门店信息以最新的一份为准

    # 安全网：同一张小票同一行在合并后仍重复（理论上不会发生）
    pos_files_overlap = pos_replaced + int(pos.duplicated(subset=["ticket_key", "line_no"]).sum())
    pos = pos.drop_duplicates(subset=["ticket_key", "line_no"])

    stores, mapping, review = build_store_registry(
        pos["store_name"].unique(),
        member["store_name"].unique() if len(member) else [],
        pd.concat([erp_s.get("customer_store_core", pd.Series(dtype=str)),
                   erp_o.get("customer_store_core", pd.Series(dtype=str))]).unique(), info)
    name_to_id = {r.real_name: r.store_id for r in stores.itertuples()}

    pos["store_id"] = pos["store_name"].map(lambda n: match_direct(n) or name_to_id.get(n))
    pos["ticket_key"] = pos["store_id"] + "|" + pos["ticket_key"].str.split("|").str[-1]
    if len(member):
        member["store_id"] = member["store_name"].map(lambda n: mapping.get(("member", n)))
    wholesale = build_wholesale(erp_s, erp_o, lambda c: mapping.get(("erp", c))) if len(erp_s) else pd.DataFrame()
    pnl = pnl.groupby(["store_id", "month", "line_item"], as_index=False).agg(
        section=("section", "first"), amount=("amount", "sum"), note=("note", "first")) if len(pnl) else pnl
    for c in ("gift_amount", "tasting_amount", "waste_amount"):
        if c in inv:
            inv[c] = inv[c].round(2)
    # 认不出门店的库存行（例如门店登记表里没有这家店）：不入库，写进待核对清单，而不是让整个分析失败
    if len(inv) and inv["store_id"].isna().any():
        miss = inv[inv["store_id"].isna()]
        review = pd.concat([review, pd.DataFrame(
            [("库存与成本汇总", f"{r.month} {r.kind}", "", 0.0, "门店未识别，未入库") for r in miss.itertuples()],
            columns=review.columns)], ignore_index=True)
        print(f"[real] 有 {len(miss)} 行库存数据认不出门店，已跳过（见门店名称匹配清单）")
        inv = inv[inv["store_id"].notna()]

    # ---- 写入数据库 ----
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    try:
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(config.REAL_SCHEMA_SQL.read_text(encoding="utf-8"))
        stores.to_sql("stores", con, if_exists="append", index=False)
        pos_cols = ["store_id", "business_date", "ticket_key", "line_no", "product_code", "product_name",
                    "category", "department", "channel", "unit_raw", "qty_raw", "qty_kg", "list_price",
                    "gross_amount", "discount_amount", "net_amount", "is_refund", "is_groupbuy",
                    "flag_gift", "flag_special", "flag_combo"]
        pos[pos_cols].to_sql("pos_sales", con, if_exists="append", index=False, chunksize=20000)
        if len(member):
            member.drop(columns=["store_name"]).to_sql("member_sales", con, if_exists="append", index=False)
        if len(wholesale):
            wholesale.to_sql("wholesale_sales", con, if_exists="append", index=False)
        if len(pnl):
            pnl[["store_id", "month", "section", "line_item", "amount", "note"]].to_sql(
                "store_pnl_monthly", con, if_exists="append", index=False)
        if len(inv):
            inv.to_sql("store_inventory_monthly", con, if_exists="append", index=False)
        src_rows = [(p.name, ftype, L.file_md5(p), None) for ftype, ps in files.items() for p in ps]
        con.executemany("INSERT INTO source_files VALUES (?,?,?,?)", src_rows)
        con.executemany("INSERT INTO metadata VALUES (?,?)", [
            ("data_source", config.REAL_DATA_SOURCE),
            ("date_range", f"{pos['business_date'].min()}~{pos['business_date'].max()}"),
            ("privacy", "会员姓名/手机号、员工姓名、工资、加盟商个人姓名均未导入"),
        ])
        bad_fk = con.execute("PRAGMA foreign_key_check").fetchall()
        con.commit()
    finally:
        con.close()

    # ---- 质量与对账报告 ----
    quality = dict(
        pos_rows=len(pos), pos_tickets=pos["ticket_key"].nunique(),
        pos_identical_lines=int(pos.duplicated(subset=[c for c in pos.columns if c not in ("line_no",)]).sum()),
        pos_files_overlap=int(pos_files_overlap),
        pos_refund_rows=int(pos["is_refund"].sum()), pos_refund_amount=float(pos.loc[pos.is_refund, "net_amount"].sum()),
        pos_zero_amount_rows=int((pos["net_amount"] == 0).sum()),
        pos_units=pos["unit_raw"].value_counts().to_dict(),
        pos_unmatched_store_rows=int(pos["store_id"].isna().sum()),
        member_rows=len(member), member_unmatched=int(member["store_id"].isna().sum()) if len(member) else 0,
        wholesale_rows=len(wholesale),
        wholesale_cost_matched=float(wholesale["cost_amount"].notna().mean()) if len(wholesale) else None,
        stores_direct=int((stores.store_type == "直营").sum()), stores_franchise=int((stores.store_type == "加盟").sum()),
        foreign_key_errors=len(bad_fk), date_min=pos["business_date"].min(), date_max=pos["business_date"].max(),
    )
    recon = build_reconciliation(db_path)
    write_reports(out_dir, quality, recon, review)
    file_info = [dict(file_name=p.name, md5=L.file_md5(p), file_type=t, type_name=TYPE_NAMES[t])
                 for t, ps in files.items() for p in ps]
    print(f"[real] 数据库已生成 → {db_path}")
    print(f"[real] 报告 → {out_dir / 'data_quality_report.md'}，{out_dir / 'reconciliation_report.md'}")
    return dict(quality=quality, recon=recon, review=review, files=file_info, skipped=skipped)


if __name__ == "__main__":
    build()
    from src.reports import generate_all
    res = generate_all()
    print(f"[real] 月度报告：{len(res)} 份，其中新版本 {int((res['结果'] == '新版本').sum())} 份 → {config.REAL_REPORT_DIR}")
