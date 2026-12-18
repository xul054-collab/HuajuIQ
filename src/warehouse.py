"""分析数据仓库（星型模型）：SQL 分析、PostgreSQL 和 Power BI 共用的一套表。

为什么要再建一层？
  业务库（huajuiq.db / huajuiq_real.db）是按“数据从哪个系统来”设计的：收银流水、经营报表、库存汇总……
  分析时更方便的是按“事实 + 维度”组织的星型模型：
    维度表（描述“是谁、是什么、在什么时候”）：dim_date、dim_store、dim_product、dim_period
    （dim_period = 周报 / 月报 / 季报的每一期，通过 bridge_period_date 对应到具体日期）
    事实表（记录“发生了多少”）：fact_sales、fact_store_day、fact_store_month、fact_member_month、
                                 fact_alert、fact_forecast
  Power BI、PostgreSQL 和 sql/ 里的分析查询都直接用这套表，模拟数据和真实数据结构完全一样。

表结构只在 TABLES 里写一次，SQLite 和 PostgreSQL 的建表语句都由它生成，保证两边一致。

用法（PowerShell）：
    python -m src.warehouse --source sim              # 模拟数据
    python -m src.warehouse --source real             # 真实 / 示例企业数据（默认金额指数化）
    python -m src.warehouse --source real --show-amounts   # 真实金额，只在本机使用
    python -m src.warehouse --source sim --postgres "postgresql://用户:密码@localhost:5432/huajuiq"
输出：outputs/warehouse/<source>/ 下的 warehouse.db（SQLite）、csv/（给 Power BI）、
      postgres/（PostgreSQL 建表和导入脚本）。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

import config

# ---------------------------------------------------------------------------
# 表结构：列名 → 类型（逻辑类型），主键，外键。逻辑类型会翻译成 SQLite / PostgreSQL 的类型。
# ---------------------------------------------------------------------------
TYPES = {
    "text": ("TEXT", "TEXT"),
    "date": ("TEXT", "DATE"),             # SQLite 没有日期类型，用 'YYYY-MM-DD' 文本
    "int": ("INTEGER", "INTEGER"),
    "bool": ("INTEGER", "BOOLEAN"),
    "money": ("REAL", "NUMERIC(24,10)"),    # 10 位小数：脱敏后的金额是很小的指数值，2 位小数会被四舍五入掉
    "num": ("REAL", "DOUBLE PRECISION"),
}

TABLES: dict[str, dict] = {
    "dim_date": dict(
        comment="日期维度：每天一行，含月份、季度、周、周几、节假日",
        cols={"date_key": "date", "month_key": "text", "year": "int", "quarter": "int", "month": "int",
              "month_index": "int", "week_start": "date", "week_key": "text", "quarter_key": "text",
              "weekday": "int", "is_weekend": "bool", "is_holiday": "bool", "holiday_name": "text"},
        pk=["date_key"]),
    "dim_period": dict(
        comment="报告期间：周报 / 月报 / 季报的每一期（只含数据完整覆盖的期间）；period_seq = 同类型内的序号，上期 = 序号 - 1",
        cols={"period_key": "text", "period_type": "text", "type_order": "int", "period_seq": "int",
              "period_start": "date", "period_end": "date", "days": "int"},
        pk=["period_key"]),
    "bridge_period_date": dict(
        comment="期间 ↔ 日期桥表：选中某一期 = 筛选出这一期的所有日期",
        cols={"period_key": "text", "date_key": "date"},
        pk=["period_key", "date_key"],
        fk={"period_key": "dim_period", "date_key": "dim_date"}),
    "dim_store": dict(
        comment="门店维度：只有代号，没有真实店名",
        cols={"store_key": "text", "store_name": "text", "store_type": "text", "region": "text"},
        pk=["store_key"]),
    "dim_product": dict(
        comment="商品维度",
        cols={"product_key": "text", "product_name": "text", "category": "text"},
        pk=["product_key"]),
    "fact_sales": dict(
        comment="销售事实：日 × 门店 × 商品 × 渠道",
        cols={"date_key": "date", "store_key": "text", "product_key": "text", "channel": "text",
              "quantity": "num", "gross_amount": "money", "discount_amount": "money", "net_amount": "money",
              "cost_amount": "money"},
        pk=["date_key", "store_key", "product_key", "channel"],
        fk={"date_key": "dim_date", "store_key": "dim_store", "product_key": "dim_product"}),
    "fact_store_day": dict(
        comment="门店日汇总：销售额、小票数、外卖额（客单价 = 销售额 / 小票数，不能从商品粒度加总）",
        cols={"date_key": "date", "store_key": "text", "net_amount": "money", "tickets": "int",
              "takeaway_amount": "money"},
        pk=["date_key", "store_key"],
        fk={"date_key": "dim_date", "store_key": "dim_store"}),
    "fact_store_month": dict(
        comment="门店月度损益：收入、成本、毛利、人工、房租、其他费用、经营利润（month_date = 当月 1 日，Power BI 时间智能用）",
        cols={"month_key": "text", "store_key": "text", "month_date": "date", "revenue": "money", "cogs": "money",
              "gross_profit": "money", "labor": "money", "rent": "money", "other_opex": "money",
              "opex": "money", "operating_profit": "money"},
        pk=["month_key", "store_key"],
        fk={"store_key": "dim_store", "month_date": "dim_date"}),
    "fact_member_month": dict(
        comment="会员月度消费（会员编号已加密，无法对应到个人）",
        cols={"member_key": "text", "month_key": "text", "store_key": "text", "month_date": "date",
              "net_amount": "money", "lines": "int"},
        pk=["member_key", "month_key", "store_key"],
        fk={"store_key": "dim_store", "month_date": "dim_date"}),
    "fact_alert": dict(
        comment="异常预警（规则 + Isolation Forest）",
        cols={"alert_id": "int", "start_date": "date", "end_date": "date", "store_key": "text",
              "store_name": "text", "object": "text", "alert_type": "text", "severity": "text",
              "severity_rank": "int", "metric": "text", "observed": "num", "baseline": "num", "change": "num", "evidence": "text",
              "to_check": "text"},
        pk=["alert_id"]),
    "fact_forecast": dict(
        comment="未来 7 天门店销售预测",
        cols={"date_key": "date", "store_key": "text", "forecast_amount": "money", "method": "text"},
        pk=["date_key", "store_key"],
        fk={"date_key": "dim_date", "store_key": "dim_store"}),
}

MONEY_COLS = {t: [c for c, ty in s["cols"].items() if ty == "money"] for t, s in TABLES.items()}


def ddl(dialect: str, schema: str | None = None) -> str:
    """生成建表语句。dialect = 'sqlite' 或 'postgres'。"""
    i = 0 if dialect == "sqlite" else 1
    q = (lambda t: f"{schema}.{t}") if schema else (lambda t: t)
    out = []
    if schema:
        out.append(f"CREATE SCHEMA IF NOT EXISTS {schema};")
    for t in reversed(list(TABLES)):                     # 先删事实表，再删维度表
        out.append(f"DROP TABLE IF EXISTS {q(t)}{' CASCADE' if dialect == 'postgres' else ''};")
    for t, s in TABLES.items():
        lines = [f"    {c} {TYPES[ty][i]}" + (" NOT NULL" if c in s["pk"] else "") for c, ty in s["cols"].items()]
        lines.append(f"    PRIMARY KEY ({', '.join(s['pk'])})")
        for c, ref in s.get("fk", {}).items():
            lines.append(f"    FOREIGN KEY ({c}) REFERENCES {q(ref)}({TABLES[ref]['pk'][0]})")
        out.append(f"-- {s['comment']}\nCREATE TABLE {q(t)} (\n" + ",\n".join(lines) + "\n);")
    # 常用查询的索引：按日期、门店、月份过滤
    for t, s in TABLES.items():
        for c in ("store_key", "month_key", "product_key"):
            if c in s["cols"] and s["pk"][0] != c:
                out.append(f"CREATE INDEX IF NOT EXISTS idx_{t}_{c} ON {q(t)}({c});")
    return "\n\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# 从业务库生成各张表
# ---------------------------------------------------------------------------
def _read(db: Path, sql: str) -> pd.DataFrame:
    con = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        return pd.read_sql(sql, con)
    finally:
        con.close()


def _has(db: Path, table: str) -> bool:
    return bool(_read(db, f"SELECT name FROM sqlite_master WHERE name = '{table}'").shape[0])


def dim_date(dates: pd.Series, holidays: pd.DataFrame | None = None) -> pd.DataFrame:
    d = pd.to_datetime(pd.Series(dates).dropna().unique())
    if not len(d):
        return pd.DataFrame(columns=list(TABLES["dim_date"]["cols"]))
    days = pd.date_range(d.min(), d.max(), freq="D")       # 连续日期：没有销售的日子也要有，Power BI 时间智能需要
    out = pd.DataFrame({"date_key": days.strftime("%Y-%m-%d")})
    out["month_key"] = days.strftime("%Y-%m")
    out["year"], out["quarter"], out["month"] = days.year, days.quarter, days.month
    first = days.min()
    out["month_index"] = (days.year - first.year) * 12 + days.month - first.month + 1
    week_start = days - pd.to_timedelta(days.day_of_week, unit="D")      # 周一开始
    out["week_start"] = week_start.strftime("%Y-%m-%d")
    out["week_key"] = week_start.strftime("%Y-%m-%d") + "周"
    out["quarter_key"] = days.year.astype(str) + "-Q" + days.quarter.astype(str)
    out["weekday"] = days.day_of_week + 1                    # 1 = 周一
    out["is_weekend"] = (days.day_of_week >= 5).astype(int)
    out["is_holiday"], out["holiday_name"] = 0, None
    if holidays is not None and len(holidays):
        h = holidays.set_index("date")
        out["is_holiday"] = out["date_key"].map(h["holiday_flag"]).fillna(0).astype(int)
        out["holiday_name"] = out["date_key"].map(h["holiday_name"])
    return out


PERIOD_TYPES = [("周报", "week_key"), ("月报", "month_key"), ("季报", "quarter_key")]
SEVERITY_EN = {"高": "High", "中": "Mid", "低": "Low"}
SEVERITY_RANK = {"High": 1, "Mid": 2, "Low": 3}


def dim_period(dd: pd.DataFrame, first: str | None, last: str | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """周报 / 月报 / 季报的每一期 + 期间↔日期桥表。

    只保留被 [first, last]（收银数据覆盖的日期）完整覆盖的期间：半周、半个月不进报表，
    否则“本期 vs 上期”会拿不完整的一期去比。"""
    cols_p, cols_b = list(TABLES["dim_period"]["cols"]), list(TABLES["bridge_period_date"]["cols"])
    if dd.empty or not first or not last:
        return pd.DataFrame(columns=cols_p), pd.DataFrame(columns=cols_b)
    periods, bridges = [], []
    for order, (ptype, col) in enumerate(PERIOD_TYPES, start=1):
        g = dd.groupby(col)["date_key"].agg(["min", "max", "count"]).reset_index()
        # 期间的理论天数：周 7 天；月、季看日历（日期维度是连续的，但首尾可能不完整）
        start = pd.to_datetime(g["min"])
        if col == "week_key":
            full_start = pd.to_datetime(g[col].str[:10])
            full_end = full_start + pd.Timedelta(days=6)
        elif col == "month_key":
            full_start = pd.to_datetime(g[col] + "-01")
            full_end = full_start + pd.offsets.MonthEnd(0)
        else:
            full_start = pd.PeriodIndex(g[col].str.replace("-", ""), freq="Q").start_time
            full_end = pd.PeriodIndex(g[col].str.replace("-", ""), freq="Q").end_time.normalize()
        ok = (full_start >= pd.Timestamp(first)) & (full_end <= pd.Timestamp(last)) & (start == full_start)
        g = g[ok.values].sort_values("min")
        if g.empty:
            continue
        periods.append(pd.DataFrame({
            "period_key": g[col].values, "period_type": ptype, "type_order": order,
            "period_seq": range(1, len(g) + 1), "period_start": g["min"].values, "period_end": g["max"].values,
            "days": g["count"].values}))
        b = dd[dd[col].isin(g[col])][[col, "date_key"]].rename(columns={col: "period_key"})
        bridges.append(b)
    p = pd.concat(periods, ignore_index=True) if periods else pd.DataFrame(columns=cols_p)
    b = pd.concat(bridges, ignore_index=True) if bridges else pd.DataFrame(columns=cols_b)
    return p[cols_p], b[cols_b]


def build_sim(db: Path = config.DB_PATH) -> dict[str, pd.DataFrame]:
    t = {}
    t["dim_store"] = _read(db, "SELECT store_id AS store_key, store_name_alias AS store_name, '直营' AS store_type, "
                               "region FROM stores ORDER BY store_id")
    t["dim_product"] = _read(db, "SELECT product_id AS product_key, product_name, category FROM products")
    t["fact_sales"] = _read(db, """
        SELECT date AS date_key, store_id AS store_key, product_id AS product_key, channel,
               SUM(quantity) AS quantity, SUM(quantity * unit_price) AS gross_amount,
               SUM(quantity * unit_price) - SUM(net_revenue) AS discount_amount,
               SUM(net_revenue) AS net_amount, SUM(cogs) AS cost_amount
        FROM sales GROUP BY date, store_id, product_id, channel""")
    t["fact_store_day"] = _read(db, """
        SELECT date AS date_key, store_id AS store_key, SUM(net_revenue) AS net_amount, NULL AS tickets,
               SUM(CASE WHEN channel = '外卖' THEN net_revenue ELSE 0 END) AS takeaway_amount
        FROM sales GROUP BY date, store_id""")
    m = _read(db, "SELECT * FROM v_store_monthly")
    t["fact_store_month"] = pd.DataFrame({
        "month_key": m["month"], "store_key": m["store_id"], "revenue": m["net_revenue"], "cogs": m["cogs"],
        "gross_profit": m["gross_profit"], "labor": m["labor"], "rent": m["rent"],
        "other_opex": m["opex"] - m["labor"] - m["rent"], "opex": m["opex"],
        "operating_profit": m["operating_profit"]})
    t["fact_member_month"] = pd.DataFrame(columns=list(TABLES["fact_member_month"]["cols"]))   # 模拟数据没有会员
    hol = _read(db, "SELECT * FROM holidays") if _has(db, "holidays") else None
    return t, hol


def build_real(db: Path = config.REAL_DB_PATH) -> dict[str, pd.DataFrame]:
    t = {}
    t["dim_store"] = _read(db, "SELECT store_id AS store_key, alias AS store_name, store_type, region "
                               "FROM stores ORDER BY store_id")
    # 同一商品编码在不同门店可能写法略有不同：取出现最多的名称和品类
    p = _read(db, """SELECT product_code AS product_key, product_name, category, COUNT(*) AS n
                     FROM pos_sales GROUP BY product_code, product_name, category""")
    p = p.sort_values("n", ascending=False).drop_duplicates("product_key")
    t["dim_product"] = p[["product_key", "product_name", "category"]].sort_values("product_key")
    t["fact_sales"] = _read(db, """
        SELECT business_date AS date_key, store_id AS store_key, product_code AS product_key, channel,
               SUM(COALESCE(qty_kg, qty_raw)) AS quantity, SUM(gross_amount) AS gross_amount,
               SUM(discount_amount) AS discount_amount, SUM(net_amount) AS net_amount, NULL AS cost_amount
        FROM pos_sales GROUP BY business_date, store_id, product_code, channel""")
    t["fact_store_day"] = _read(db, """
        SELECT business_date AS date_key, store_id AS store_key, SUM(net_amount) AS net_amount,
               COUNT(DISTINCT ticket_key) AS tickets,
               SUM(CASE WHEN channel = '外卖' THEN net_amount ELSE 0 END) AS takeaway_amount
        FROM pos_sales GROUP BY business_date, store_id""")
    m = _read(db, "SELECT * FROM v_direct_pnl_month")
    t["fact_store_month"] = pd.DataFrame({
        "month_key": m["month"], "store_key": m["store_id"], "revenue": m["revenue"], "cogs": m["cogs"],
        "gross_profit": m["gross_profit"], "labor": m["labor"], "rent": m["rent"],
        "other_opex": pd.to_numeric(m["opex"]) - pd.to_numeric(m["labor"]) - pd.to_numeric(m["rent"]),
        "opex": m["opex"], "operating_profit": m["operating_profit"]})
    t["fact_member_month"] = _read(db, """
        SELECT member_key, month AS month_key, store_id AS store_key, SUM(net_amount) AS net_amount,
               COUNT(*) AS lines
        FROM member_sales WHERE store_id IS NOT NULL GROUP BY member_key, month, store_id""")
    t["_store_real_names"] = _read(db, "SELECT real_name FROM stores")["real_name"].tolist()   # 只用于品牌脱敏
    return t, None


def build(source: str, mask: bool | None = None, with_models: bool = True, db: Path | None = None
          ) -> dict[str, pd.DataFrame]:
    """source = 'sim' 或 'real'。mask：金额换成指数（真实数据默认 True）。db：业务库路径（默认按 config）。"""
    from src import dashboard_data as D
    if source == "sim":
        db = Path(db or config.DB_PATH)
        t, hol = build_sim(db)
        mode = D.SIM
    else:
        db = Path(db or config.REAL_DB_PATH)
        t, hol = build_real(db)
        mode = D.REAL
    if mask is None:
        mask = source == "real" and not (config.DEMO_MODE or config.UPLOAD_ONLY)

    # 模型结果：异常预警、未来 7 天预测
    al = pd.DataFrame(columns=list(TABLES["fact_alert"]["cols"]))
    fc = pd.DataFrame(columns=list(TABLES["fact_forecast"]["cols"]))
    if with_models:
        from src import anomaly, forecast
        a = anomaly.detect_sim(db) if source == "sim" else anomaly.detect_real(db)
        a = anomaly.mask_alerts(a, mask)
        store_by_name = dict(zip(t["dim_store"]["store_name"], t["dim_store"]["store_key"]))
        al = pd.DataFrame({
            "alert_id": range(1, len(a) + 1), "start_date": a["start"].values, "end_date": a["end"].values,
            "store_key": a["store"].map(store_by_name).values, "store_name": a["store"].values,
            "object": a["object"].values, "alert_type": a["type"].values,
            "severity": a["severity"].map(SEVERITY_EN).fillna(a["severity"]).values,
            "metric": a["metric"].values, "observed": a["observed"].values, "baseline": a["baseline"].values,
            "change": a["change"].values, "evidence": a["evidence"].values, "to_check": a["to_check"].values})
        try:
            daily = (D.sim_daily_store(db).rename(columns={"net_revenue": "y"}) if source == "sim" else
                     D.real_pos_daily(db).rename(columns={"net_amount": "y"}))
            r = forecast.run(daily[["date", "store", "y"]])
            store_by_name_all = dict(zip(t["dim_store"]["store_name"], t["dim_store"]["store_key"]))
            fc = pd.DataFrame({"date_key": pd.to_datetime(r.future["date"]).dt.strftime("%Y-%m-%d"),
                               "store_key": r.future["store"].map(store_by_name_all),
                               "forecast_amount": r.future["forecast"], "method": r.info["chosen_name"]})
            fc = fc.dropna(subset=["store_key"])
        except ValueError:                       # 数据太短，做不了预测
            pass
    t["fact_alert"], t["fact_forecast"] = al, fc

    for name in ("fact_store_month", "fact_member_month"):        # 月度事实表：当月 1 日，用来关联日期维度
        t[name]["month_date"] = t[name]["month_key"].astype(str) + "-01"
    dates = pd.concat([t["fact_sales"]["date_key"], t["fact_store_day"]["date_key"], fc["date_key"],
                       t["fact_store_month"]["month_date"], t["fact_member_month"]["month_date"]])
    t["dim_date"] = dim_date(dates, hol)
    t["fact_alert"]["severity_rank"] = t["fact_alert"]["severity"].map(SEVERITY_RANK)
    sd = pd.to_datetime(t["fact_store_day"]["date_key"])
    t["dim_period"], t["bridge_period_date"] = dim_period(
        t["dim_date"], sd.min().strftime("%Y-%m-%d") if len(sd) else None,
        sd.max().strftime("%Y-%m-%d") if len(sd) else None)

    if mask:
        # 品牌名换成“品牌”：商品名、预警里的对象和证据
        from src.real.stores import brand_words, redact
        words = brand_words(t.get("_store_real_names", []), Path(config.REAL_RAW_DIR) / "redact_words.txt")
        t["dim_product"]["product_name"] = t["dim_product"]["product_name"].map(lambda v: redact(v, words))
        for c in ("object", "evidence"):
            t["fact_alert"][c] = t["fact_alert"][c].map(lambda v: redact(v, words))
        base = D.real_masker(True, db).base
        for name, cols in MONEY_COLS.items():
            for c in cols:
                t[name][c] = pd.to_numeric(t[name][c], errors="coerce") / base * 100
    # 统一列顺序和类型
    out = {}
    for name, spec in TABLES.items():
        df = t[name].reindex(columns=list(spec["cols"]))
        for c, ty in spec["cols"].items():
            if ty in ("money", "num"):
                df[c] = pd.to_numeric(df[c], errors="coerce").astype(float)
            elif ty in ("int", "bool"):
                df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
        out[name] = df.reset_index(drop=True)
    out["_meta"] = pd.DataFrame([("source", source), ("amounts", "指数（首月直营收银总额 = 100）" if mask else "元")],
                                columns=["key", "value"])
    return out


# ---------------------------------------------------------------------------
# 输出：SQLite / CSV / PostgreSQL
# ---------------------------------------------------------------------------
def write_sqlite(tables: dict[str, pd.DataFrame], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    try:
        con.executescript(ddl("sqlite"))
        con.execute("PRAGMA foreign_keys = ON")
        for name in TABLES:
            tables[name].to_sql(name, con, if_exists="append", index=False)
        tables["_meta"].to_sql("warehouse_meta", con, index=False)
        bad = con.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise ValueError(f"外键检查失败：{bad[:5]}")
        con.commit()
    finally:
        con.close()
    return path


def write_csv(tables: dict[str, pd.DataFrame], folder: Path) -> Path:
    """UTF-8 带 BOM：Excel 和 Power BI 打开中文不乱码。"""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name in TABLES:
        tables[name].to_csv(folder / f"{name}.csv", index=False, encoding="utf-8-sig")
    return folder


def write_postgres_scripts(folder: Path, csv_folder: Path, schema: str = "huajuiq") -> Path:
    """生成 PostgreSQL 的建表脚本和导入脚本（用 psql 运行，不需要 Python 驱动）。"""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "01_schema.sql").write_text(ddl("postgres", schema), encoding="utf-8")
    lines = ["-- 用法：psql \"连接地址\" -f 02_load.sql   （在本文件所在文件夹运行）", "\\set ON_ERROR_STOP on"]
    for name in TABLES:
        cols = ", ".join(TABLES[name]["cols"])
        lines.append(f"\\copy {schema}.{name} ({cols}) FROM '{(Path(csv_folder) / (name + '.csv')).as_posix()}' "
                     "WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')")
    (folder / "02_load.sql").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


def _pg_value(v):
    if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NA:
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    return v


def write_postgres(tables: dict[str, pd.DataFrame], url: str, schema: str = "huajuiq") -> None:
    """用 psycopg（pip install "psycopg[binary]"）直接写入 PostgreSQL。"""
    try:
        import psycopg
    except ImportError:
        raise SystemExit('需要先安装 PostgreSQL 驱动：pip install "psycopg[binary]"') from None
    with psycopg.connect(url) as con:
        with con.cursor() as cur:
            cur.execute(ddl("postgres", schema))
            for name in TABLES:
                df = tables[name]
                cols = list(TABLES[name]["cols"])
                with cur.copy(f"COPY {schema}.{name} ({', '.join(cols)}) FROM STDIN") as cp:
                    for row in df[cols].itertuples(index=False):
                        cp.write_row([_pg_value(v) for v in row])
        con.commit()


def export(source: str, mask: bool | None = None, out_dir: Path | None = None, postgres_url: str | None = None,
           with_models: bool = True, db: Path | None = None) -> dict:
    out_dir = Path(out_dir or (config.OUTPUT_DIR / "warehouse" / source))
    tables = build(source, mask, with_models, db)
    db = write_sqlite(tables, out_dir / "warehouse.db")
    csv = write_csv(tables, out_dir / "csv")
    pg = write_postgres_scripts(out_dir / "postgres", csv)
    if postgres_url:
        write_postgres(tables, postgres_url)
    counts = {n: len(tables[n]) for n in TABLES}
    return dict(db=db, csv=csv, postgres=pg, counts=counts, amounts=tables["_meta"].set_index("key").loc["amounts", "value"])


def main(argv=None) -> None:
    from src.agent.llm import load_env
    load_env()                               # 从 .env 读取 HUAJUIQ_PG_URL（数据库地址含密码，只放在 .env 里）
    ap = argparse.ArgumentParser(description="生成分析数据仓库（星型模型）")
    ap.add_argument("--source", choices=["sim", "real"], default="sim")
    ap.add_argument("--show-amounts", action="store_true", help="真实数据导出真实金额（只在本机使用）")
    ap.add_argument("--postgres", default=os.environ.get("HUAJUIQ_PG_URL"), help="PostgreSQL 连接地址（可选）")
    a = ap.parse_args(argv)
    mask = False if a.show_amounts else None
    r = export(a.source, mask, postgres_url=a.postgres)
    print(f"[warehouse] 金额单位：{r['amounts']}")
    for n, c in r["counts"].items():
        print(f"  {n:<18} {c:>8,} 行")
    print(f"[warehouse] SQLite → {r['db']}")
    print(f"[warehouse] CSV（给 Power BI）→ {r['csv']}")
    print(f"[warehouse] PostgreSQL 脚本 → {r['postgres']}")
    if a.postgres:
        print("[warehouse] 已写入 PostgreSQL（schema: huajuiq）")
    else:
        print("[warehouse] 没有设置 PostgreSQL 地址（.env 里的 HUAJUIQ_PG_URL），这次只生成了本地文件")


if __name__ == "__main__":
    main()
