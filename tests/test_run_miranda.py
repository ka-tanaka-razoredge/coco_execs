"""Tests for run_miranda (the miranda tool for Coco)."""

import json

import coco


def tool_call_message(name: str, arguments: dict) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }
                    ],
                }
            }
        ]
    }


def test_list_miranda_tools_is_answered_by_code_without_second_llm_call(monkeypatch):
    calls = []

    def fake_call_llm(messages, tools=None):
        calls.append(messages)
        return tool_call_message("list_miranda_tools", {})

    monkeypatch.setattr(coco, "call_llm", fake_call_llm)

    result = coco.run_miranda("List your tool")

    assert len(calls) == 1
    names = [tool["name"] for tool in result["tool_results"][0]]
    assert names == ["hideko", "andy", "yukari"]
    assert result["answer"].startswith("Miranda のツール:\n- hideko: ")
    for name in names:
        assert f"- {name}: " in result["answer"]


def test_miranda_is_not_given_query_razor_edge():
    names = {tool["function"]["name"] for tool in coco.MIRANDA_OWN_TOOL_LIST}
    assert "andy" in names
    assert "query_razor_edge" not in names
    assert "query_razor_edge" not in coco.MirandaAgent.system_prompt
    # Coco の LLM にも見せない (Coco は miranda に依頼するだけ)
    assert "query_razor_edge" not in [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]


def test_tools_miranda_passes_request_as_is_without_coco_llm(monkeypatch):
    request = "Fetch data that is { name: '仰木 彬' } from sailing_ships"
    received = []

    def fake_run_miranda(text):
        received.append(text)
        return {"answer": "見つかりました", "tool_results": []}

    def no_coco_llm(*args, **kwargs):
        raise AssertionError("Coco's LLM must not be called for /tools miranda")

    monkeypatch.setattr(coco, "run_miranda", fake_run_miranda)
    monkeypatch.setitem(coco.TOOL_HANDLERS, "miranda", lambda args: fake_run_miranda(args["request"]))
    monkeypatch.setattr(coco, "call_llm", no_coco_llm)

    result = coco.run_tools_skill(f"/tools miranda {request}")

    assert received == [request]
    assert result["answer"] == "見つかりました"
    assert result["tool"] == "miranda"


def test_tools_miranda_returns_error_text(monkeypatch):
    monkeypatch.setitem(coco.TOOL_HANDLERS, "miranda", lambda args: {"tool_name": "miranda", "error": "boom"})
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError()))

    result = coco.run_tools_skill("/tools miranda hello")

    assert result["answer"] == "boom"


def test_andy_answer_is_returned_without_another_miranda_llm_call(monkeypatch):
    calls = []

    def fake_call_llm(messages, tools=None):
        calls.append(messages)
        return tool_call_message("andy", {"question": "{ name: 仰木 彬 }"})

    received = []
    monkeypatch.setattr(coco, "call_llm", fake_call_llm)
    monkeypatch.setitem(
        coco.TOOL_HANDLERS,
        "andy",
        lambda args: received.append(args)
        or {"answer": "仰木 彬 は 1 件です", "query": "SELECT 1", "rows": {"results": [{"id": 821}]}},
    )

    result = coco.run_miranda("Fetch data that is { name: 仰木 彬 } from sailing_ships")

    assert len(calls) == 1
    assert received == [{"question": "{ name: 仰木 彬 }"}]
    assert result["answer"] == "仰木 彬 は 1 件です"
    assert result["query"] == "SELECT 1"
    assert result["rows"] == {"results": [{"id": 821}]}


def test_list_miranda_tools_lists_yukari_tools_when_asked(monkeypatch):
    calls = []

    def fake_call_llm(messages, tools=None):
        calls.append(messages)
        return tool_call_message("list_miranda_tools", {"agent": "yukari"})

    monkeypatch.setattr(coco, "call_llm", fake_call_llm)

    result = coco.run_miranda("list yukari's tools")

    assert len(calls) == 1
    names = [tool["name"] for tool in result["tool_results"][0]]
    assert names == ["get_tweets", "wiki_do"]
    assert result["answer"].startswith("Yukari のツール:\n- get_tweets: ")


def test_list_miranda_tools_rejects_unknown_agent(monkeypatch):
    monkeypatch.setattr(
        coco, "call_llm", lambda messages, tools=None: tool_call_message("list_miranda_tools", {"agent": "bob"})
    )

    result = coco.run_miranda("list bob's tools")

    assert "agent must be one of" in result["error"]
