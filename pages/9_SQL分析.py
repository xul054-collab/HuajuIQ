"""SQL 分析：每个业务问题一段 SQL，直接在分析数据仓库（星型模型）上运行，显示问题、SQL 和结果。"""
import streamlit as st

from src import dashboard_data as D
from src import dashboard_ui as U
from src import sql_library as S

U.page_setup("SQL 分析")
mode, mk = U.sidebar()

st.caption("数据先整理成**星型模型**（维度表：日期、门店、商品；事实表：销售、门店日汇总、月度损益、会员、预警、预测），"
           "下面每个业务问题都用一段 SQL 回答。同一份 SQL 在 SQLite 和 PostgreSQL 上都能运行，"
           "Power BI 也使用这套表。")

with st.spinner("正在准备分析数据仓库（第一次约 10 秒）…"):
    db = U.load("warehouse_db", U._mtime(D.config.DB_PATH if mode == D.SIM else D.config.REAL_DB_PATH),
                mode, mk.enabled)
counts = S.table_counts(db)
queries = S.load_queries()
ok = [q for q in queries if S.runnable(q, counts)]
skipped = [q for q in queries if not S.runnable(q, counts)]

pick = st.selectbox("选择一个业务问题", ok, format_func=lambda q: f"{q.file[:2]}. {q.question}")
c1, c2 = st.columns([3, 2])
c1.markdown(f"**问题**：{pick.question}")
c2.markdown(f"**用到**：{pick.techniques}")
st.markdown(f"**怎么看**：{pick.reading}")

df = S.run(pick, db)
U.table(df, mk, height=min(420, 38 + 35 * len(df)))
st.caption(f"共 {len(df)} 行。" + ("金额为指数（首月直营收银总额 = 100），品牌名已隐藏。" if mk.enabled else ""))
with st.expander("查看 SQL", expanded=True):
    sql = "\n".join(line for line in pick.sql.splitlines() if not line.startswith("--"))
    st.code(sql.strip(), language="sql")

if skipped:
    st.caption("当前数据缺少需要的表，暂时不能运行：" + "；".join(f"{q.file[:2]}. {q.question}" for q in skipped))

with st.expander("数据仓库里有哪些表"):
    from src.warehouse import TABLES
    st.dataframe([{"表": t, "说明": s["comment"], "行数": counts.get(t, 0), "主键": ", ".join(s["pk"])}
                  for t, s in TABLES.items()], hide_index=True)

st.subheader("给 Power BI 用的数据")
st.caption("下载星型模型的 9 张表（CSV，UTF-8），按项目 powerbi/README.md 的步骤在 Power BI Desktop 里搭报表。"
           + ("当前为脱敏版本：金额为指数，品牌名已隐藏，门店只有代号。" if mk.enabled else ""))


@st.cache_data(show_spinner=False)
def _csv_zip(db_path: str, version: str) -> bytes:
    import io
    import zipfile
    from pathlib import Path
    folder = Path(db_path).parent / "csv"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(folder.glob("*.csv")):
            z.write(f, f.name)
    return buf.getvalue()


st.download_button("⬇️ 下载 Power BI 数据（CSV 压缩包）", _csv_zip(str(db), U._mtime(db)),
                   file_name="HuajuIQ_PowerBI数据.zip", mime="application/zip")
