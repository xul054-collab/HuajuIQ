"""AI 经营助手：用中文提问，助手调用系统里的分析工具取数，再组织成回答。"""
import streamlit as st

from src import dashboard_data as D
from src import dashboard_ui as U
from src.agent import llm
from src.agent.router import EXAMPLES
from src.agent.tools import Toolbox

U.page_setup("AI 经营助手")
mode, mk = U.sidebar()

MODE_FNS = ("run_forecast", "abc_table", "capability_report", "alerts")


def load(name, *args):
    """助手的工具用带缓存的方式读数据，和其他页面共用缓存。"""
    if name in MODE_FNS:
        return U.cached(name, *args)
    return U.sim(name, *args) if name.startswith("sim_") else U.real(name, *args)


tb = Toolbox(mode, mk, load)

cfg = llm.settings()
gpt_ok, why = llm.availability(mode, cfg)
use_gpt = st.toggle("使用 GPT 回答", value=gpt_ok, disabled=not gpt_ok,
                    help="关闭时使用规则模式：按关键词调用工具，不需要 API，也不花钱。")
used = st.session_state.setdefault("gpt_calls", 0)
if use_gpt and used >= cfg.max_calls:
    use_gpt = False
    st.warning(f"本次打开网站已经调用 GPT {used} 次，达到上限（{cfg.max_calls} 次），先改用规则模式。"
               "上限可以在 .env 里用 HUAJUIQ_AI_MAX_CALLS 修改。")
if use_gpt:
    st.caption(f"🤖 GPT 模式（模型 {cfg.model}，本次已用 {used}/{cfg.max_calls} 次）：GPT 决定调用哪些分析工具，"
               "只收到工具返回的汇总结果，再组织成回答。数字仍然全部来自工具。")
else:
    st.caption("📏 规则模式：按关键词判断要查什么，再调用系统里的分析工具（SQL 汇总、利润拆解、异常预警、"
               "销量预测、商品分类、对账）。回答里的每个数字都来自工具，不会凭空编造。")
    if not gpt_ok:
        st.caption(f"ℹ️ {why}")
if mk.enabled:
    st.caption("金额已隐藏，显示为指数。")

key = f"chat_{mode}_{mk.enabled}"                    # 换数据或切换隐藏金额时，对话分开保存
history = st.session_state.setdefault(key, [])


def show(msg):
    with st.chat_message(msg["role"]):
        st.markdown(msg["text"])
        if msg.get("by"):
            st.caption(f"回答方式：{msg['by']}")
        for r in msg.get("results", []):
            arg = "，".join(str(v) for v in (r.args or {}).values() if v)
            with st.expander(f"查看依据：{r.title}" + (f"（{arg}）" if arg and arg not in r.title else "")):
                if r.table is not None and len(r.table):
                    U.table(r.table, D.Masker(True) if getattr(r, "masked", False) else mk)
                st.caption(f"工具：`{r.name}`　参数：{r.args or '无'}　数据来源：{r.source}")


for msg in history:
    show(msg)

if not history:
    st.markdown("**可以这样问：**")
    cols = st.columns(3)
    for i, ex in enumerate(EXAMPLES):
        if cols[i % 3].button(ex, key=f"ex_{i}", use_container_width=True):
            st.session_state["_ask"] = ex
            st.rerun()

q = st.chat_input("输入问题，例如：哪家门店利润最高？") or st.session_state.pop("_ask", None)
if q:
    history.append({"role": "user", "text": q})
    with st.spinner("GPT 正在分析…" if use_gpt else "正在查询数据…"):
        context = [{"role": m["role"], "text": m["text"]} for m in history[:-1]]
        a = llm.answer(q, tb, use_gpt, cfg, context=context)
    if a.mode.startswith("GPT"):
        st.session_state["gpt_calls"] = used + 1
    history.append({"role": "assistant", "text": a.text, "results": a.results, "by": a.mode})
    st.rerun()

if history and st.button("🧹 清空对话"):
    st.session_state[key] = []
    st.rerun()
