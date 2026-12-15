"""Tests for Nabiki (Kyoko's agent for finance; it has no tools yet and answers from knowledge)."""

import json

import pytest

from tools.kyoko.tools.nabiki import agent as nabiki


def tool_call(name, args, call_id="call_1"):
    return {
        "content": "",
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        ],
    }


def fake_llm(monkeypatch, replies):
    calls = []
    replies = iter(replies)

    def fake_call_llm(messages, tools=None):
        calls.append((list(messages), tools))
        return next(replies)

    monkeypatch.setattr(nabiki, "call_llm", fake_call_llm)
    return calls


def test_tool_spec_takes_request():
    assert nabiki.TOOL_SPEC["function"]["name"] == "nabiki"
    assert nabiki.TOOL_SPEC["function"]["parameters"]["required"] == ["request"]


def test_answers_in_one_call_without_tools(monkeypatch):
    calls = fake_llm(monkeypatch, [{"content": " 知識にはありません。 "}])

    result = nabiki.run_nabiki("電気代の請求書が届かない")

    assert result == {"answer": "知識にはありません。", "tool_results": []}
    assert len(calls) == 1
    messages, tools = calls[0]
    # ツールがないうちは LLM にツールを渡さない
    assert tools is None
    assert messages[0]["role"] == "system"
    assert messages[0]["content"].startswith("# Nabiki")
    assert messages[1] == {"role": "user", "content": "電気代の請求書が届かない"}


def test_unknown_tool_call_is_returned_as_error_and_llm_answers(monkeypatch):
    calls = fake_llm(monkeypatch, [tool_call("kyoko", {"query": "SHOW TABLES"}), {"content": "答えられません。"}])

    result = nabiki.run_nabiki("テーブル一覧")

    assert result["answer"] == "答えられません。"
    assert result["tool_results"][0]["tool"] == "kyoko"
    assert "unknown tool: kyoko" in result["tool_results"][0]["result"]["error"]
    # エラーは tool メッセージとして LLM に見せる
    assert calls[1][0][-1]["role"] == "tool"
    assert "unknown tool" in calls[1][0][-1]["content"]


def test_system_prompt_includes_knowledge(monkeypatch, tmp_path):
    configurations = tmp_path / "configurations"
    knowledge = configurations / "knowledge"
    knowledge.mkdir(parents=True)
    (configurations / "NABIKI.md").write_text("# Nabiki\n", encoding="utf-8")
    (knowledge / "0100.md").write_text("tepco web で検索して login\n", encoding="utf-8")
    (knowledge / "0100.md:Zone.Identifier").write_text("[ZoneTransfer]\n", encoding="utf-8")
    monkeypatch.setattr(nabiki, "CONFIGURATIONS_DIR", configurations)
    monkeypatch.setattr(nabiki, "CONFIGURATION_FILE", configurations / "NABIKI.md")
    monkeypatch.setattr(nabiki, "KNOWLEDGE_DIR", knowledge)

    prompt = nabiki.build_system_prompt()

    assert prompt.startswith("# Nabiki")
    assert "## 知識\n<!-- knowledge/0100.md -->\ntepco web で検索して login" in prompt
    assert "ZoneTransfer" not in prompt


def test_empty_request_is_rejected():
    with pytest.raises(ValueError):
        nabiki.run_nabiki("  ")
