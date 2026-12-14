"""Tests for Yukari (Miranda's agent for tweets and the Do DokuWiki)."""

import json
import re

import pytest

import coco
from tools.miranda import agent as miranda
from tools.miranda.tools.yukari import agent as yukari


def test_registered_as_miranda_tool():
    names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
    for name in ("yukari", "get_tweets", "wiki_do"):
        # Coco の LLM 呼び出しには渡さない (Coco は miranda に依頼するだけ)
        assert name not in names
        assert name in miranda.MIRANDA_TOOL_HANDLERS
    # Miranda の LLM 呼び出しには Yukari だけを渡し、Yukari のツールは渡さない
    assert "yukari" in miranda.MIRANDA_OWN_TOOL_NAMES
    assert "get_tweets" not in miranda.MIRANDA_OWN_TOOL_NAMES
    assert "wiki_do" not in miranda.MIRANDA_OWN_TOOL_NAMES


def test_run_miranda_returns_yukari_answer_without_second_llm_call(monkeypatch):
    calls = []

    def fake_call_llm(messages, tools=None):
        calls.append(messages)
        return {"choices": [{"message": tool_call("yukari", {"request": "devil の tweet"})}]}

    monkeypatch.setattr(coco, "call_llm", fake_call_llm)
    monkeypatch.setitem(
        coco.TOOL_HANDLERS, "yukari", lambda args: {"answer": f"got {args['request']}", "tool_results": []}
    )

    result = coco.run_miranda("devil の tweet")

    assert len(calls) == 1
    assert result["answer"] == "got devil の tweet"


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

    monkeypatch.setattr(yukari, "call_llm", fake_call_llm)
    return calls


def test_fetches_tweets_and_answers(monkeypatch):
    calls = fake_llm(
        monkeypatch,
        [tool_call("get_tweets", {"keyword": "devil"}), {"content": "devil の tweet は 1 件です。"}],
    )
    fetched = []

    def fake_get_tweets(page=1, limit=100, keyword=None):
        fetched.append((page, limit, keyword))
        return [{"text": "devil"}]

    monkeypatch.setattr(yukari, "get_tweets", fake_get_tweets)

    result = yukari.yukari("devil を含む tweet は?")

    assert result["answer"] == "devil の tweet は 1 件です。"
    assert fetched == [(1, 100, "devil")]
    assert result["tool_results"] == [
        {"tool": "get_tweets", "arguments": {"keyword": "devil"}, "result": [{"text": "devil"}]}
    ]
    assert calls[0][1] == yukari.YUKARI_OWN_TOOL_LIST
    assert calls[1][0][-1]["role"] == "tool"
    assert '"devil"' in calls[1][0][-1]["content"]


def test_wiki_search_then_get_page(monkeypatch):
    fake_llm(
        monkeypatch,
        [
            tool_call("wiki_do", {"action": "search", "keyword": "start"}, "call_1"),
            tool_call("wiki_do", {"action": "get_page", "page": "start"}, "call_2"),
            {"content": "start ページの内容です。"},
        ],
    )

    class FakeWiki:
        def search(self, keyword):
            return [{"id": keyword}]

        def get_page(self, page):
            return f"====== {page} ======"

    monkeypatch.setattr(yukari, "get_wiki_do", lambda: FakeWiki())

    result = yukari.yukari("start ページを読んで")

    assert result["answer"] == "start ページの内容です。"
    assert [r["result"] for r in result["tool_results"]] == [[{"id": "start"}], "====== start ======"]


def test_tool_error_is_shown_to_llm(monkeypatch):
    calls = fake_llm(
        monkeypatch,
        [tool_call("wiki_do", {"action": "get_page"}), {"content": "ページ名が必要です。"}],
    )

    result = yukari.yukari("ページを読んで")

    assert result["tool_results"][0]["result"] == {"error": "page is required when action=get_page"}
    assert "page is required" in calls[1][0][-1]["content"]


def test_unknown_tool_is_an_error_result(monkeypatch):
    fake_llm(monkeypatch, [tool_call("andy", {"question": "q"}), {"content": "できません。"}])

    result = yukari.yukari("q")

    assert "unknown tool: andy" in result["tool_results"][0]["result"]["error"]


def test_last_step_has_no_tools(monkeypatch):
    replies = [tool_call("wiki_do", {"action": "list_pages"}, f"call_{i}") for i in range(yukari.MAX_STEPS - 1)]
    calls = fake_llm(monkeypatch, [*replies, {"content": "一覧です。"}])

    class FakeWiki:
        def list_pages(self):
            return ["start"]

    monkeypatch.setattr(yukari, "get_wiki_do", lambda: FakeWiki())

    result = yukari.yukari("一覧")

    assert result["answer"] == "一覧です。"
    assert len(calls) == yukari.MAX_STEPS
    assert [tools for _, tools in calls][-1] is None


def test_long_tool_result_is_truncated_for_llm(monkeypatch):
    calls = fake_llm(monkeypatch, [tool_call("get_tweets", {}), {"content": "a"}])
    monkeypatch.setattr(yukari, "get_tweets", lambda **_: "x" * (yukari.RESULT_CHAR_LIMIT * 2))

    yukari.yukari("q")

    assert len(calls[1][0][-1]["content"]) <= yukari.RESULT_CHAR_LIMIT + 3


def test_empty_request_is_rejected():
    with pytest.raises(ValueError):
        yukari.yukari("  ")


def test_system_prompt_has_yukari_md():
    assert yukari.build_system_prompt().startswith("# Yukari")


def test_call_llm_unmasks_tool_arguments(monkeypatch):
    sent = {}

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            content = sent["payload"]["messages"][-1]["content"]
            placeholder = re.search(r"<<V\d+>>", content).group(0)
            return {
                "choices": [
                    {"message": tool_call("get_tweets", {"keyword": placeholder})}
                ]
            }

    def fake_post(url, json, timeout):
        sent["payload"] = json
        return FakeResponse()

    monkeypatch.setattr(yukari.requests, "post", fake_post)

    message = yukari.call_llm([{"role": "user", "content": "keyword { name: 仰木 彬 } で探して"}])

    assert "仰木 彬" not in sent["payload"]["messages"][-1]["content"]
    assert json.loads(message["tool_calls"][0]["function"]["arguments"]) == {"keyword": "仰木 彬"}
