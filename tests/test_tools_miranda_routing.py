"""Tests for /tools with Miranda's agents: routing by `#tool` marks (a workflow)."""

import json

import coco
from tools.miranda import agent as miranda


def no_coco_llm(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("Coco's LLM must not be called")

    monkeypatch.setattr(coco, "call_llm", fail)


def fake_agents(monkeypatch, calls):
    handlers = dict(coco.TOOL_HANDLERS)
    handlers["andy"] = lambda args: calls.append(("andy", args)) or {"answer": "andy answer"}
    handlers["yukari"] = lambda args: calls.append(("yukari", args)) or {"answer": "yukari answer"}
    handlers["hideko"] = lambda args: calls.append(("hideko", args)) or [{"type": "Foundation"}]
    monkeypatch.setattr(coco, "TOOL_HANDLERS", handlers)


def test_hideko_has_its_own_tool():
    names = [tool["name"] for tool in miranda.list_miranda_tools("hideko")]
    assert names == ["generate_discs"]
    assert "generate_discs" not in [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]  # Coco には見せない
    assert "generate_discs" not in miranda.MIRANDA_OWN_TOOL_NAMES  # Miranda の LLM には渡さない
    assert "generate_discs" in coco.TOOL_HANDLERS


def test_marks_are_matched_only_against_given_agents_tools_in_tools_order():
    request = "#wiki_do Do の手順と #query_razor_edge の件数"
    assert miranda.agents_marked_in_request(["andy", "yukari"], request) == ["andy", "yukari"]
    assert miranda.agents_marked_in_request(["yukari", "andy"], request) == ["yukari", "andy"]
    assert miranda.agents_marked_in_request(["hideko"], request) == []
    # # のないツール名、名前が続くもの、自然な言い方は符帳ではない
    assert miranda.agents_marked_in_request(["yukari"], "get_tweets で探して") == []
    assert miranda.agents_marked_in_request(["yukari"], "#get_tweets2 で探して") == []
    assert miranda.agents_marked_in_request(["yukari"], "大谷のツイート") == []
    assert miranda.agents_marked_in_request(["yukari"], "大谷の#get_tweets。") == ["yukari"]


def test_single_marked_agent_gets_request_as_is(monkeypatch):
    no_coco_llm(monkeypatch)
    calls = []
    fake_agents(monkeypatch, calls)

    result = coco.run_tools_skill("/tools andy, yukari #get_tweets 大谷のツイート")

    assert calls == [("yukari", {"request": "#get_tweets 大谷のツイート"})]
    assert result["answer"] == "yukari answer"
    assert result["tools"] == ["andy", "yukari"]
    assert result["tool"] == "yukari"


def test_multiple_marked_agents_are_called_in_tools_order(monkeypatch):
    no_coco_llm(monkeypatch)
    calls = []
    fake_agents(monkeypatch, calls)
    request = "#wiki_do Do の手順と #generate_discs Sail を1つ と #query_razor_edge 件数"

    result = coco.run_tools_skill(f"/tools yukari, hideko, andy {request}")

    assert calls == [
        ("yukari", {"request": request}),
        ("hideko", {"text": request}),
        ("andy", {"question": request}),
    ]
    assert result["answer"] == (
        "Yukari:\nyukari answer\n\n"
        f"Hideko:\n{json.dumps([{'type': 'Foundation'}])}\n\n"
        "Andy:\nandy answer"
    )
    assert len(result["tool_results"]) == 3


def test_no_mark_is_left_to_miranda_with_only_given_agents(monkeypatch):
    received = []

    def fake_call_llm(messages, tools=None):
        received.append((messages, tools))
        return {"choices": [{"message": {"role": "assistant", "content": "miranda answer"}}]}

    monkeypatch.setattr(coco, "call_llm", fake_call_llm)

    result = coco.run_tools_skill("/tools yukari 大谷のツイートを探して")

    assert result["answer"] == "miranda answer"
    assert result["tool"] == "miranda"
    [(messages, tools)] = received
    assert [tool["function"]["name"] for tool in tools] == ["yukari"]
    assert messages[1]["content"] == "大谷のツイートを探して"
    assert "use only these tool(s): yukari" in messages[0]["content"]


def test_mixing_agents_with_other_tools_keeps_normal_tools_command(monkeypatch):
    called = []
    monkeypatch.setattr(coco, "run_miranda_agents", lambda *args: called.append(args))
    monkeypatch.setattr(coco, "retrieve_knowledge", lambda query: [])
    monkeypatch.setattr(coco, "load_learned_knowledge", lambda: [])
    monkeypatch.setattr(
        coco,
        "call_llm",
        lambda messages, tools=None: {"choices": [{"message": {"role": "assistant", "content": "ok"}}]},
    )

    coco.run_tools_skill("/tools yukari, web_search #get_tweets 大谷")

    assert called == []
