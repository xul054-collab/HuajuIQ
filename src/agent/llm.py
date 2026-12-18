"""GPT 模式：让 GPT 决定调用哪些工具、怎么组织语言；数字仍然只能来自工具。

工作方式（OpenAI Responses API 的“函数调用”）：
  1. 把问题 + 工具说明（TOOL_SPECS）发给 GPT；
  2. GPT 回复“我要调用 store_ranking(metric=…)”；
  3. 我们在本地执行这个工具，只把工具返回的汇总结果发回给 GPT；
  4. GPT 根据结果写出回答。最多来回 MAX_STEPS 次。

安全与隐私：
  - API 密钥只从环境变量或项目根目录的 .env 文件读取（.env 已在 .gitignore 里，不会上传、不会打包）。
  - 只发送工具的汇总结果（门店别名、按月汇总），不发送原始明细，也不发送会员、员工信息。
  - 真实公司数据：默认不允许发给 GPT；需要公司同意后在 .env 里设置 HUAJUIQ_AI_ALLOW_REAL=1，
    并且发送时金额一律指数化（不管页面上是否隐藏金额）。
  - 公开网站上关闭 GPT，避免陌生人消耗你的额度。
  - 每个会话有调用次数上限；GPT 出错或没有密钥时，自动退回规则模式。
  - 不使用 openai 这个第三方包，直接用 Python 自带的 urllib 发请求，所以不需要额外安装。
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable

import config
from src import dashboard_data as D
from src.agent import router
from src.agent.tools import TOOL_SPECS, ToolResult, Toolbox

API_URL = "https://api.openai.com/v1/responses"
DEFAULT_MODEL = "gpt-6-luna"           # 最便宜的通用档；可以在 .env 里用 OPENAI_MODEL 修改
MAX_STEPS = 4                          # 一个问题里最多来回几次（防止无限调用工具）
DEFAULT_MAX_CALLS = 20                 # 每个浏览器会话最多调用 GPT 多少次

INSTRUCTIONS = """你是一家连锁零售企业的经营分析助手，用简体中文回答。
规则：
1. 所有数字必须来自工具返回的结果，不允许自己估算或编造；工具没有的数据就说“系统里没有这项数据”。
2. 先给结论，再给 2~4 条依据；回答简短，不要超过 250 字。
3. 如果金额显示为“指数”，说明金额已脱敏，也用“指数”表述，不要换算成元。
4. 对账差异、异常预警只能说“可能的原因”，并注明“待财务/门店确认”，不要下定论。
5. 门店只用系统里的名称（例如“门店A”“直营店1”），不要猜测真实店名或地址。
6. 问题和经营数据无关时，礼貌说明你只能回答经营数据相关的问题。
7. 问一段时间（季度、半年、全年、几个月）时，用 period_summary 一次查完，不要逐月调用 kpi_overview。
8. 同一个工具、同样的参数不要重复调用。"""


# ---------------------------------------------------------------------------
# 读取设置
# ---------------------------------------------------------------------------
def load_env(path=None) -> None:
    """读取项目根目录的 .env（格式：KEY=VALUE，每行一个）。已经在环境变量里的不覆盖。"""
    path = path or (config.ROOT / ".env")
    try:
        lines = open(path, encoding="utf-8-sig").read().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


@dataclass
class Settings:
    key: str
    model: str
    max_calls: int
    allow_real: bool

    @property
    def has_key(self) -> bool:
        return bool(self.key)


def settings() -> Settings:
    load_env()
    try:
        max_calls = int(os.environ.get("HUAJUIQ_AI_MAX_CALLS", DEFAULT_MAX_CALLS))
    except ValueError:
        max_calls = DEFAULT_MAX_CALLS
    return Settings(key=os.environ.get("OPENAI_API_KEY", "").strip(),
                    model=os.environ.get("OPENAI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
                    max_calls=max_calls,
                    allow_real=os.environ.get("HUAJUIQ_AI_ALLOW_REAL", "0").strip() == "1")


def availability(mode: str, s: Settings | None = None) -> tuple[bool, str]:
    """这个数据模式下能不能用 GPT，以及原因（显示在页面上）。"""
    s = s or settings()
    if config.PUBLIC_SITE or config.UPLOAD_ONLY:
        return False, "公开网站上不开放 GPT 模式（避免消耗 API 额度），这里使用规则模式。"
    if not s.has_key:
        return False, "没有找到 OPENAI_API_KEY。在项目文件夹的 .env 文件里填入密钥后重启网站即可启用。"
    if mode == D.REAL and not config.DEMO_MODE and not s.allow_real:
        return False, ("真实公司数据默认不发给 GPT。如果公司同意，在 .env 里加一行 HUAJUIQ_AI_ALLOW_REAL=1；"
                       "发送时金额一律指数化。模拟数据可以直接使用 GPT。")
    return True, f"GPT 模式可用（模型：{s.model}）。"


# ---------------------------------------------------------------------------
# 调用 OpenAI
# ---------------------------------------------------------------------------
class LLMError(Exception):
    pass


def http_post(body: dict, key: str, timeout: int = 60) -> dict:
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        hint = {401: "密钥无效或已撤销", 404: "模型名不存在，请检查 .env 里的 OPENAI_MODEL",
                429: "额度用完或请求太频繁"}.get(e.code, "")
        raise LLMError(f"HTTP {e.code} {hint} {msg[:200]}".strip()) from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise LLMError(f"连接不上 OpenAI：{getattr(e, 'reason', e)}") from None


def tool_defs() -> list[dict]:
    return [{"type": "function", "name": n, "description": s["description"], "parameters": s["parameters"]}
            for n, s in TOOL_SPECS.items()]


def fix_markdown(text: str) -> str:
    """中文标点紧贴在 ** 里面时网页不会加粗（会显示成 **结论：**）。把标点挪到 ** 外面。"""
    text = re.sub(r"\*\*([^*\n]+?)([：:，,。；;、])\*\*", r"**\1**\2", text)
    return text


def _text(resp: dict) -> str:
    if resp.get("output_text"):
        return resp["output_text"]
    parts = []
    for item in resp.get("output", []):
        if item.get("type") == "message":
            for c in item.get("content", []):
                if c.get("type") in ("output_text", "text"):
                    parts.append(c.get("text", ""))
    return "\n".join(p for p in parts if p).strip()


def gpt_answer(q: str, tb: Toolbox, s: Settings, post: Callable[[dict, str], dict] = http_post,
               context: list[dict] | None = None) -> router.Answer:
    """一问一答。context：之前几轮的问答（只含文字，用于理解“那它呢？”这类追问）。"""
    if tb.mode == D.REAL and not config.DEMO_MODE:
        # 真实数据发给 GPT 前：金额强制指数化，品牌名换成“品牌”
        words = tb.load("redact_words")
        base_load = tb.load
        safe_load = lambda name, *a: D.redact_obj(base_load(name, *a), words)   # noqa: E731
        tb = Toolbox(tb.mode, tb.mk if tb.mk.enabled else base_load("real_masker", True), safe_load)
    stores, months = tb.stores(), tb.months()
    note = (f"当前数据：{'模拟数据' if tb.mode == D.SIM else '示例企业数据' if config.DEMO_MODE else '真实数据（脱敏）'}；"
            f"门店：{'、'.join(stores[:20])}；数据月份：{months[0]} ~ {months[-1]}；"
            f"金额单位：{'指数（首月直营收银总额 = 100）' if tb.mk.enabled else '元'}。")
    inp: list = [{"role": m["role"], "content": m["text"]} for m in (context or [])[-6:]]
    inp.append({"role": "user", "content": q})
    results: list[ToolResult] = []
    for _ in range(MAX_STEPS):
        resp = post({"model": s.model, "instructions": INSTRUCTIONS + "\n" + note, "input": inp,
                     "tools": tool_defs(), "max_output_tokens": 1200, "store": False}, s.key)
        calls = [o for o in resp.get("output", []) if o.get("type") == "function_call"]
        if not calls:
            text = _text(resp)
            if not text:
                raise LLMError("GPT 没有返回文字")
            return router.Answer(fix_markdown(text), results, mode=f"GPT（{s.model}）")
        inp += resp["output"]
        for c in calls:
            try:
                args = json.loads(c.get("arguments") or "{}")
                r = tb.run(c["name"], args)
                results.append(r)
                out = r.as_text()
            except Exception as e:                           # 参数不对等：告诉 GPT，让它换个方式
                out = f"工具调用失败：{type(e).__name__}: {str(e)[:100]}"
            inp.append({"type": "function_call_output", "call_id": c["call_id"], "output": out})
    raise LLMError("工具调用次数过多")


def answer(q: str, tb: Toolbox, use_gpt: bool, s: Settings | None = None,
           post: Callable[[dict, str], dict] = http_post, context: list[dict] | None = None) -> router.Answer:
    """页面调用的入口：能用 GPT 就用，出任何错都退回规则模式并说明原因。"""
    if not use_gpt:
        return router.answer(q, tb)
    s = s or settings()
    ok, why = availability(tb.mode, s)
    if not ok:
        a = router.answer(q, tb)
        a.text = f"_{why}_\n\n" + a.text
        return a
    try:
        return gpt_answer(q, tb, s, post, context)
    except Exception as e:
        a = router.answer(q, tb)
        msg = str(e).replace(s.key, "***") if s.key else str(e)       # 错误信息里绝不出现密钥
        a.text = f"_GPT 暂时不可用（{msg[:160]}），已改用规则模式回答。_\n\n" + a.text
        return a
