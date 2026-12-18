"""GPT 模式：用假的 OpenAI 接口测试（测试不会联网，也不会花钱）。"""
import json

import pytest

import config
from src import dashboard_data as D
from src.agent import llm
from src.agent.tools import Toolbox
from tests.test_agent import loader, real_db, sim_tb  # noqa: F401  （复用夹具）

FAKE_KEY = "fake-test-key-123"          # 假的，测试不联网


@pytest.fixture(autouse=True)
def not_public(monkeypatch):
    """公开网站版里 PUBLIC_SITE=True 会关闭 GPT；这里的测试默认在本地版环境下运行。"""
    monkeypatch.setattr(config, "PUBLIC_SITE", False)


def settings(**kw):
    base = dict(key=FAKE_KEY, model="fake-model", max_calls=5, allow_real=False)
    base.update(kw)
    return llm.Settings(**base)


class FakeGPT:
    """第一次要求调用一个工具，第二次根据工具结果写回答。记录每次收到的请求。"""

    def __init__(self, tool="store_ranking", args=None, reply="直营店最好。"):
        self.requests, self.tool, self.args, self.reply = [], tool, args or {"metric": "operating_profit"}, reply

    def __call__(self, body, key):
        self.requests.append((json.loads(json.dumps(body, ensure_ascii=False)), key))
        if len(self.requests) == 1:
            return {"output": [{"type": "function_call", "call_id": "c1", "name": self.tool,
                                "arguments": json.dumps(self.args, ensure_ascii=False)}]}
        return {"output": [{"type": "message", "content": [{"type": "output_text", "text": self.reply}]}]}


def test_load_env_reads_file_without_overriding(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("# 注释\nOPENAI_API_KEY = 'abc'\nOPENAI_MODEL=m1\nEMPTY=\n", encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_MODEL", "already-set")
    llm.load_env(f)
    import os
    assert os.environ["OPENAI_API_KEY"] == "abc" and os.environ["OPENAI_MODEL"] == "already-set"
    monkeypatch.delenv("OPENAI_API_KEY")


def test_tool_loop_runs_tools_and_returns_gpt_text(sim_tb):
    fake = FakeGPT()
    a = llm.answer("哪家店利润最高", sim_tb, True, settings(), post=fake)
    assert a.text == "直营店最好。" and a.mode.startswith("GPT")
    assert [r.name for r in a.results] == ["store_ranking"]
    body2 = fake.requests[1][0]
    out = [i for i in body2["input"] if isinstance(i, dict) and i.get("type") == "function_call_output"][0]
    assert "门店排名" in out["output"] and "数据来源" in out["output"]       # GPT 收到的是工具汇总结果
    assert {t["name"] for t in body2["tools"]} == set(llm.TOOL_SPECS)
    assert fake.requests[0][1] == FAKE_KEY and body2["store"] is False


def test_bad_arguments_are_reported_back_not_crash(sim_tb):
    fake = FakeGPT(tool="store_ranking", args={"metric": "revenue", "unknown": 1})
    a = llm.answer("排名", sim_tb, True, settings(), post=fake)
    assert a.mode.startswith("GPT")                                     # 多余参数被忽略


def test_falls_back_to_rules_and_never_shows_key(sim_tb):
    def broken(body, key):
        raise llm.LLMError(f"HTTP 401 密钥无效 {key}")
    a = llm.answer("哪家店利润最高", sim_tb, True, settings(), post=broken)
    assert a.mode == "规则模式" and "GPT 暂时不可用" in a.text and FAKE_KEY not in a.text
    assert "门店排名" in a.text


def test_no_key_or_public_site_uses_rules(sim_tb, monkeypatch):
    a = llm.answer("哪家店利润最高", sim_tb, True, settings(key=""), post=FakeGPT())
    assert a.mode == "规则模式" and "OPENAI_API_KEY" in a.text
    monkeypatch.setattr(config, "PUBLIC_SITE", True)
    assert llm.availability(D.SIM, settings())[0] is False


def test_real_data_needs_consent_and_is_always_masked(real_db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "DEMO_MODE", False)
    monkeypatch.setattr(config, "PUBLIC_SITE", False)
    tb = Toolbox(D.REAL, D.Masker(False), loader(D.REAL, real_db))       # 页面上没有隐藏金额
    fake = FakeGPT()
    a = llm.answer("哪家店利润最高", tb, True, settings(allow_real=False), post=fake)
    assert not fake.requests and a.mode == "规则模式"                    # 没有同意：一次都不调用
    a = llm.answer("哪家店利润最高", tb, True, settings(allow_real=True), post=fake)
    sent = json.dumps([r[0] for r in fake.requests], ensure_ascii=False)
    assert a.mode.startswith("GPT") and "指数" in sent and "¥" not in sent   # 发出去的金额全部指数化
    assert a.results[0].masked


def test_step_limit(sim_tb):
    def always_tool(body, key):
        return {"output": [{"type": "function_call", "call_id": "x", "name": "data_coverage", "arguments": "{}"}]}
    a = llm.answer("循环", sim_tb, True, settings(), post=always_tool)
    assert a.mode == "规则模式" and "工具调用次数过多" in a.text
