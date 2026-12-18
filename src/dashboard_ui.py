"""看板公用的界面组件：侧边栏（数据来源切换、隐藏金额）、配色、格式化、缓存。"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

import config
from src import dashboard_data as D

# 分类配色：固定顺序分配给实体（门店/品类），不随排名变化。已通过色盲安全校验的默认色板。
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
GRAY = "#9c9c9c"
TEXT_2 = "#666666"

# 英文字段名 → 中文显示名（表格表头、图表提示框都用这一份）
LABELS = {
    "month": "月份", "date": "日期", "store": "门店", "store_name_alias": "门店", "store_id": "门店编号",
    "alias": "门店", "store_type": "门店类型", "product_name": "商品", "product_id": "商品编号",
    "category": "品类", "channel": "渠道", "unit": "单位",
    "net_revenue": "净销售收入", "revenue": "收入", "cogs": "销售成本", "gross_profit": "毛利",
    "gross_margin": "毛利率", "opex": "经营费用", "operating_profit": "经营利润", "operating_margin": "经营利润率",
    "prev_net_revenue": "上月净销售收入", "revenue_mom": "收入环比", "prev_operating_profit": "上月经营利润",
    "labor": "人工", "rent": "租金", "utilities": "水电", "marketing": "营销", "waste_cost": "报损成本",
    "labor_ratio": "人工占比", "rent_ratio": "租金占比", "gross_profit_ratio": "毛利率",
    "operating_profit_ratio": "经营利润率", "net_quantity": "净销量(kg)", "net_quantity_kg": "净销量(kg)",
    "net_amount": "销售额", "tickets": "小票数", "takeaway_amount": "外卖销售额", "qty_kg": "重量(kg)",
    "promo_revenue_share": "促销收入占比", "revenue_incl_tax": "批发收入(含税)", "cost_amount": "批发成本",
    "gross_margin_incl_tax": "毛利率(含税口径)", "customers": "客户数", "customer_type": "客户类型",
    "pos_sales": "终端销售", "purchases_from_hq": "从总部进货", "hq_cost": "总部成本",
    "waste_qty": "报损量(kg)", "available_qty": "可供销售量(kg)", "waste_rate": "损耗率",
}
RATIO_WORDS = ("margin", "ratio", "mom", "share", "rate", "率", "占比", "环比")
COUNT_COLS = {"tickets", "customers", "lines"}


def is_ratio(col: str) -> bool:
    return any(w in str(col) for w in RATIO_WORDS)


def table(df: pd.DataFrame, masker: "D.Masker | None" = None, height: int | None = None) -> None:
    """显示数据表：表头改成中文，金额加千分位，比率显示为百分比，空值显示为 —。"""
    money_fmt = "{:,.1f}" if masker is not None and masker.enabled else "{:,.0f}"
    fmt = {}
    for c in df.columns:
        if pd.api.types.is_numeric_dtype(df[c]):
            fmt[LABELS.get(c, c)] = ("{:.1%}" if is_ratio(c) else "{:,.0f}" if c in COUNT_COLS
                                     else "{:,.1f}" if "kg" in str(c) or "qty" in str(c) else money_fmt)
    shown = df.rename(columns=LABELS)
    kw = {"hide_index": True}
    if height:
        kw["height"] = height
    st.dataframe(shown.style.format(fmt, na_rep="—"), **kw)


def page_setup(title: str) -> None:
    """页面标题。（页面配置 set_page_config 在入口 app.py 里统一设置）"""
    st.title(title)


def sidebar() -> tuple[str, D.Masker]:
    """在每个页面渲染同一个侧边栏；选择结果存在 session_state 里，换页面时保持不变。"""
    modes = D.available_modes()
    if not modes:
        if config.UPLOAD_ONLY:
            welcome()
            st.stop()
        st.error("还没有数据库。请先在 PowerShell 运行：python -m src.pipeline")
        st.stop()
    if st.session_state.get("mode") not in modes:
        st.session_state["mode"] = modes[0]
    mode = st.sidebar.radio("数据来源", modes, index=modes.index(st.session_state["mode"]), format_func=D.mode_label)
    st.session_state["mode"] = mode

    masker = D.Masker(False)
    if mode == D.REAL:
        hide = st.sidebar.toggle("隐藏金额（对外展示时打开）",
                                 value=st.session_state.get("hide", not (config.DEMO_MODE or config.UPLOAD_ONLY)))
        st.session_state["hide"] = hide
        masker = cached_real_masker(hide, _mtime(config.REAL_DB_PATH))
        if config.UPLOAD_ONLY:
            st.sidebar.caption("门店一律显示代号。" + (masker.label if hide else ""))
            if st.session_state.get("guest") is not None and st.session_state["guest"].kind == "temp":
                st.caption("数据来源：**你上传的数据**（访客临时空间）。退出访客模式时清除，"
                           f"关掉网页后 {config.GUEST_TTL_HOURS} 小时没有使用自动清除；需要保留请下载数据包。")
            else:
                st.caption("数据来源：**你上传的数据**。只有你能看到，退出后保留。")
        elif config.DEMO_MODE:
            st.sidebar.caption("门店一律显示代号。" + (masker.label if hide else ""))
            st.caption("数据来源：**虚构的示例企业数据**（格式与公司系统导出一致，内容全部由程序生成）。")
        else:
            st.sidebar.caption("门店一律显示代号。" + (masker.label if hide else "当前显示真实金额，请勿对外展示。"))
            st.caption("数据来源：**经授权的公司内部数据（脱敏）**，仅限本地使用。")
    else:
        st.caption("数据来源：**模拟数据**（程序生成，不代表任何真实企业）。")
    if config.DEMO_MODE:
        st.sidebar.caption("🎬 演示版 · 全部为虚构数据")
    return mode, masker


def _mtime(p: Path) -> str:
    """缓存的“版本号”：文件路径 + 修改时间。空白上传版里每个访客的路径不同，所以缓存不会串到别人那里。"""
    p = Path(p)
    return f"{p}|{p.stat().st_mtime if p.exists() else 0.0}"


@st.cache_data(show_spinner=False)
def cached_real_masker(hide: bool, db_mtime: str) -> D.Masker:
    return D.real_masker(hide)


@st.cache_data(show_spinner="正在读取数据…")
def load(fn_name: str, db_mtime: str, *args):
    """按函数名调用 dashboard_data 里的函数；数据库文件更新后（mtime 变化）自动重新读取。"""
    return getattr(D, fn_name)(*args)


def sim(fn_name: str, *args):
    return load(fn_name, _mtime(config.DB_PATH), *args)


def _hiding() -> bool:
    return bool(st.session_state.get("hide")) and st.session_state.get("mode") == D.REAL


def _redact(obj):
    """隐藏金额（对外展示）时，顺便把商品名、预警文字里的品牌名换成“品牌”。"""
    if not _hiding():
        return obj
    return D.redact_obj(obj, load("redact_words", _mtime(config.REAL_DB_PATH)))


def real(fn_name: str, *args):
    return _redact(load(fn_name, _mtime(config.REAL_DB_PATH), *args))


def color_map(keys) -> dict:
    """实体 → 颜色。按实体名称排序后固定分配，筛选时颜色不会变。"""
    keys = sorted(set(keys))
    return {k: SERIES[i] if i < len(SERIES) else GRAY for i, k in enumerate(keys)}


def style(fig, y_title: str = "", height: int = 360):
    fig.update_layout(template="plotly_white", height=height, margin=dict(l=10, r=10, t=40, b=10),
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None),
                      hoverlabel=dict(bgcolor="white"), font=dict(size=13))
    fig.update_yaxes(title=y_title, gridcolor="#eeeeee", zerolinecolor="#cccccc")
    fig.update_xaxes(title=None, showgrid=False)
    fig.update_traces(selector=dict(type="scatter"), line=dict(width=2))
    return fig


def money(v, masker: D.Masker | None = None) -> str:
    if v is None or pd.isna(v):
        return "—"
    if masker is not None and masker.enabled:
        return f"{v:,.1f}"
    return f"¥{v:,.0f}"


def pct(v) -> str:
    return "—" if v is None or pd.isna(v) else f"{v:.1%}"


def table_view(df: pd.DataFrame, label: str = "查看数据表", masker: "D.Masker | None" = None) -> None:
    with st.expander(label):
        table(df, masker)


def _time_axis(fig, df, x):
    """月份（2026-05）按原样当作类别显示，不让 Plotly 自动改成英文 “May 2026”；日期显示为 月-日。"""
    if x not in getattr(df, "columns", []) or not len(df):
        return fig
    sample = str(df[x].iloc[0])
    if re.fullmatch(r"\d{4}-\d{2}", sample):
        fig.update_xaxes(type="category", categoryorder="category ascending")
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", sample):
        fig.update_xaxes(tickformat="%m-%d", hoverformat="%Y-%m-%d")
    return fig


def _hover(fig, df, value_col: str, horizontal: bool = False):
    """提示框里的数值格式：比率显示百分比；金额显示千分位整数；指数等较小的数保留一位小数。"""
    small = value_col in getattr(df, "columns", []) and len(df) and df[value_col].abs().max() < 1000
    f = ".1%" if is_ratio(value_col) else (",.1f" if small else ",.0f")
    (fig.update_xaxes if horizontal else fig.update_yaxes)(hoverformat=f)
    return fig


def bar(df, x, y, color=None, cmap=None, y_title="", height=360, **kw):
    horizontal = kw.get("orientation") == "h"
    fig = px.bar(df, x=x, y=y, color=color, color_discrete_map=cmap,
                 color_discrete_sequence=[SERIES[0]], labels=LABELS, **kw)
    fig.update_traces(marker_line_width=0)
    fig.update_layout(bargap=0.35)
    fig = _time_axis(style(fig, y_title, height), df, x)
    return _hover(fig, df, x if horizontal else y, horizontal)


def line(df, x, y, color=None, cmap=None, y_title="", height=360, **kw):
    fig = px.line(df, x=x, y=y, color=color, color_discrete_map=cmap,
                  color_discrete_sequence=[SERIES[0]], labels=LABELS, **kw)
    fig.update_layout(hovermode="x unified")
    return _hover(_time_axis(style(fig, y_title, height), df, x), df, y)


def scatter(df, x, y, color=None, cmap=None, height=380, **kw):
    fig = px.scatter(df, x=x, y=y, color=color, color_discrete_map=cmap, labels=LABELS,
                     color_discrete_sequence=SERIES, **kw)
    fig.update_traces(marker=dict(size=10, line=dict(width=2, color="white")))
    fig = style(fig, LABELS.get(y, y), height)
    fig.update_xaxes(title=LABELS.get(x, x), showgrid=True, gridcolor="#eeeeee")
    return fig


def cached(fn_name: str, mode: str, *args):
    """模式相关的计算（预测、分类）：按对应数据库的修改时间缓存。"""
    db = config.DB_PATH if mode == D.SIM else config.REAL_DB_PATH
    r = load(fn_name, _mtime(db), mode, *args) if fn_name in ("run_forecast", "abc_table",
                                                                "capability_report", "alerts") \
        else load(fn_name, _mtime(db), *args)
    return _redact(r) if mode == D.REAL else r


STATUS_ICON = {"可用": "✅ 可用", "数据不足": "⚠️ 数据不足", "缺少数据": "❌ 缺少数据", "开发中": "🛠️ 开发中"}


def upload_box() -> None:
    """首页的上传区：拖入 Excel → 自动识别 → 入库分析 → 生成历史报告。"""
    if config.PUBLIC_SITE and not config.UPLOAD_ONLY:
        st.caption("公开演示网站：为保护访客数据，已关闭上传功能。下载演示包在自己电脑上运行，可以体验上传。")
        return
    from src import history
    from src.uploads import process_uploads

    first_time = not Path(config.REAL_DB_PATH).exists()
    with st.expander("📂 上传数据：把公司系统导出的 Excel 拖进来，系统自动识别并分析", expanded=first_time):
        st.caption("支持：收银销售流水、会员消费明细、ERP 销货单/出库单、直营门店经营报表、门店库存与成本汇总、门店信息表。"
                   "文件名随意，系统按内容识别；有哪类数据就分析哪类。同一时间段重复上传时，以最新的文件为准。"
                   + ("文件只保存在你自己的空间里，其他人看不到。" if config.UPLOAD_ONLY
                      else "文件只保存在本机 data\\raw\\uploads\\ 中。"))
        if config.DEMO_MODE:
            st.info("演示提示：可以把项目里 samples\\可上传的9月示例文件 文件夹中的文件拖进来，"
                    "看系统自动识别、分析，并生成 9 月的历史报告。")
        key = f"uploader_{st.session_state.get('upload_round', 0)}"
        files = st.file_uploader("拖入文件，或点击选择", type=["xlsx"], accept_multiple_files=True, key=key)
        if files and config.UPLOAD_ONLY:
            big = [f.name for f in files if f.size > config.MAX_UPLOAD_MB * 1024 * 1024]
            if big:
                st.error(f"这些文件超过 {config.MAX_UPLOAD_MB} MB，网站版暂不支持：{'、'.join(big)}。可以按月份拆开再上传。")
                files = [f for f in files if f.name not in big]
        if files and st.button(f"开始分析这 {len(files)} 个文件", type="primary"):
            with st.status("正在处理…", expanded=True) as status:
                res = process_uploads([(f.name, f.getvalue()) for f in files], progress=status.write)
                status.update(label="处理完成", state="complete")
            st.session_state["last_upload"] = res
            st.session_state["upload_round"] = st.session_state.get("upload_round", 0) + 1
            if res["built"]:
                st.cache_data.clear()
                st.session_state["mode"] = D.REAL
            st.rerun()

        res = st.session_state.get("last_upload")
        if res:
            t = pd.DataFrame(res["files"], columns=["文件", "结果", "识别为", "说明"])
            st.dataframe(t, hide_index=True)
            if res["built"]:
                st.success(f"已完成分析，并更新了月度报告（新增或更新 {res['reports_new']} 份，共 {res['reports_total']} 份）。"
                           f"左侧数据来源已切换到“{D.mode_label(D.REAL)}”，可以到“历史报告”页查看。")
            elif res.get("error"):
                st.warning(res["error"])
            elif not res["new"]:
                st.info("没有新的可识别文件，数据库没有变化。")

        log = history.list_uploads(config.REAL_HISTORY_DB)
        if len(log):
            st.markdown("**上传记录**（系统会记住每次上传的文件）")
            st.dataframe(log.rename(columns={"uploaded_at": "上传时间", "file_name": "文件", "type_name": "识别为",
                                             "status": "结果", "note": "说明"}).fillna(""),
                         hide_index=True, height=200)


SEVERITY_ICON = {"高": "🔴 高", "中": "🟠 中", "低": "🟡 低"}


def mask_alerts(al: pd.DataFrame, masker: D.Masker) -> pd.DataFrame:
    from src.anomaly import mask_alerts as _mask
    return _mask(al, masker.enabled)


def alert_box(mode: str, masker: D.Masker, days: int = 31, top: int = 3) -> None:
    """首页的“需要关注”：数据最后一个月里的高、中级预警。"""
    al = cached("alerts", mode)
    if not len(al):
        return
    latest = pd.to_datetime(al["end"]).max()
    recent = al[(pd.to_datetime(al["end"]) >= latest - pd.Timedelta(days=days)) & al["severity"].isin(["高", "中"])]
    if not len(recent):
        return
    recent = recent.assign(_s=recent["severity"].map({"高": 0, "中": 1})).sort_values(["_s", "start"], ascending=[True, False])
    with st.container(border=True):
        st.markdown(f"**⚠️ 需要关注：最近一个月有 {len(recent)} 条预警**"
                    f"（高 {int((recent['severity'] == '高').sum())} 条），详见左侧“异常预警”页")
        for r in mask_alerts(recent.head(top), masker).itertuples():
            st.markdown(f"- {SEVERITY_ICON[r.severity]}｜{r.start[:7] if r.start.endswith('-01') and r.end.endswith(('30', '31', '28', '29')) else r.start}"
                        f"｜{r.store}｜**{r.type}**：{r.evidence}")


# ---------------------------------------------------------------------------
# 空白上传版：欢迎页、示例文件下载、清除自己的数据
# ---------------------------------------------------------------------------
@st.cache_resource(show_spinner="正在准备示例文件…")
def sample_zip() -> bytes:
    """生成一套虚构示例企业的 Excel（6–8 月 + 9 月促销），打包成 zip 供访客下载试用。"""
    import io
    import tempfile
    import zipfile
    from src import sample_company
    tmp = Path(tempfile.mkdtemp(prefix="huajuiq_sample_"))
    sample_company.generate(base_dir=tmp / "示例企业数据", upload_dir=tmp / "9月示例文件")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(tmp.rglob("*.xlsx")):
            z.write(f, f.relative_to(tmp))
    return buf.getvalue()


def welcome() -> None:
    st.title("HuajuIQ 连锁零售经营分析")
    st.markdown("上传门店系统导出的 Excel，系统会自动识别数据类型、清洗入库，并生成经营看板、异常预警、"
                "销量预测和按岗位的月度报告。**有哪类数据就分析哪类**，至少需要一份收银销售流水。")
    c = st.columns(3)
    c[0].markdown("**1. 上传**\n\n收银流水必传；经营报表、库存成本、会员消费、ERP 销货单可选")
    c[1].markdown("**2. 自动分析**\n\n识别文件类型、匹配门店、对账、异常检测、预测")
    c[2].markdown("**3. 查看结果**\n\n左侧各页面 + 历史报告；也可以用 AI 助手提问")
    if st.button("📦 没有数据？先准备一套虚构的示例文件试试") or st.session_state.get("want_sample"):
        st.session_state["want_sample"] = True
        st.download_button("⬇️ 下载示例文件（zip，约 5 MB）", sample_zip(),
                           file_name="HuajuIQ_示例文件.zip", mime="application/zip")
    st.caption("示例文件里的企业、门店和数字全部由程序生成。解压后把“示例企业数据”里的文件一起拖进下面的上传框；"
               "之后再上传“9月示例文件”，可以看到系统识别出“收入增长、利润下降”。")
    st.warning("**隐私提示**：请不要上传含有顾客姓名、手机号、员工工资等个人信息的文件。"
               "系统读取时会丢弃这些字段，门店一律显示为代号。你的数据只保存在你自己的空间里，其他人看不到；"
               "左侧“数据包”可以把上传过的文件备份到自己电脑。")
    upload_box()
