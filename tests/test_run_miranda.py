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


def test_miranda_tool_list_reaches_chat_ui_as_cards(monkeypatch):
    monkeypatch.setattr(
        coco, "call_llm", lambda messages, tools=None: tool_call_message("list_miranda_tools", {})
    )

    # /tools miranda、/tools <agent> (符帳なし)、Coco のプロンプトで呼んだ LLM が miranda を選ぶ経路
    responses = [
        coco.ask(coco.AskRequest(query="/tools miranda list your tools")),
        coco.ask(coco.AskRequest(query="/tools andy, yukari list your tools")),
        coco._run_miranda_route(
            "list your tools",
            [],
            {"tool_calls": [{"function": {"name": "miranda", "arguments": '{"request": "list your tools"}'}}]},
        ),
    ]

    # Miranda の一覧はすべて Miranda 直属の agent なので、agent の段だけ
    for response in responses:
        assert [card["name"] for card in response["agent_cards"]] == ["hideko", "andy", "yukari"]
        assert all(card["description"] for card in response["agent_cards"])
        assert "tool_cards" not in response
        assert "descendant_cards" not in response


def test_sub_agent_tool_list_is_tool_cards(monkeypatch):
    monkeypatch.setattr(
        coco,
        "call_llm",
        lambda messages, tools=None: tool_call_message("list_miranda_tools", {"agent": "andy"}),
    )

    response = coco.ask(coco.AskRequest(query="/tools miranda list andy's tools"))

    # Andy の一覧は Andy のツールなので、ツールの段
    assert response["tool_cards"] == coco.list_miranda_tools("andy")
    assert "agent_cards" not in response


def test_miranda_answer_has_no_cards(monkeypatch):
    monkeypatch.setattr(
        coco, "run_tool_react", lambda *a, **k: ("答え", [])
    )
    monkeypatch.setattr(
        coco, "call_llm", lambda messages, tools=None: {"choices": [{"message": {"content": "答え"}}]}
    )

    response = coco.ask(coco.AskRequest(query="/tools miranda こんにちは"))

    for key in coco.TOOL_CARD_GROUPS:
        assert key not in response


def test_miranda_is_not_given_query_razor_edge():
    names = {tool["function"]["name"] for tool in coco.MIRANDA_OWN_TOOL_LIST}
    assert "andy" in names
    assert "query_razor_edge" not in names
    assert "query_razor_edge" not in coco.MirandaAgent.system_prompt
    # Coco の LLM 呼び出しにも渡さない (Coco は miranda に依頼するだけ)
    assert "query_razor_edge" not in [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]


def test_tools_miranda_passes_request_as_is_without_coco_llm(monkeypatch):
    request = "Fetch data that is { name: '仰木 彬' } from sailing_ships"
    received = []

    def fake_run_miranda(text):
        received.append(text)
        return {"answer": "見つかりました", "tool_results": []}

    def no_coco_llm(*args, **kwargs):
        raise AssertionError("Coco must not call the LLM for /tools miranda")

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
    assert received == [{"question": "Fetch data that is { name: 仰木 彬 } from sailing_ships"}]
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
    assert names == ["get_tweets", "wiki_do", "search_knowledge_on_demand"]
    assert result["answer"].startswith("Yukari のツール:\n- get_tweets: ")


def test_list_miranda_tools_rejects_unknown_agent(monkeypatch):
    monkeypatch.setattr(
        coco, "call_llm", lambda messages, tools=None: tool_call_message("list_miranda_tools", {"agent": "bob"})
    )

    result = coco.run_miranda("list bob's tools")

    assert "agent must be one of" in result["error"]


# ---------- agent には、LLM が書いた依頼文ではなく元の依頼文を渡す ----------

def test_yukari_gets_the_original_request_not_the_llm_copy(monkeypatch):
    # llama31 は「コーラ」を「カトラ」と書き写し、英語に言い換えた (実機で確認)
    monkeypatch.setattr(
        coco,
        "call_llm",
        lambda messages, tools=None: tool_call_message("yukari", {"request": "What tweets mention the word カトラ?"}),
    )
    received = []
    monkeypatch.setitem(
        coco.TOOL_HANDLERS, "yukari", lambda args: received.append(args) or {"answer": "ok", "tool_results": []}
    )

    coco.run_miranda("コーラという語を含むtweet", agents=["yukari"])

    assert received == [{"request": "コーラという語を含むtweet"}]


def test_andy_and_hideko_get_the_original_text(monkeypatch):
    received = {}
    monkeypatch.setitem(coco.TOOL_HANDLERS, "andy", lambda args: received.setdefault("andy", args) and {"answer": "ok"})
    monkeypatch.setitem(coco.TOOL_HANDLERS, "hideko", lambda args: received.setdefault("hideko", args) and [])
    replies = iter(
        [
            tool_call_message("andy", {"question": "how many ships"}),
            tool_call_message("hideko", {"text": "a ship"}),
            {"choices": [{"message": {"role": "assistant", "content": "できました"}}]},
        ]
    )
    monkeypatch.setattr(coco, "call_llm", lambda messages, tools=None: next(replies))

    coco.run_miranda("sailing_ships は何件?")
    # Hideko は Miranda の ReAct (run_tool_react) から呼ばれる
    coco.run_miranda("帆船の disc を作って")

    assert received["andy"] == {"question": "sailing_ships は何件?"}
    assert received["hideko"] == {"text": "帆船の disc を作って"}


def test_list_miranda_tools_arguments_are_not_replaced(monkeypatch):
    call = {"function": {"name": "list_miranda_tools", "arguments": '{"agent": "yukari"}'}}

    coco._pass_original_request(call, "list yukari's tools")

    assert call["function"]["arguments"] == '{"agent": "yukari"}'


def test_coco_passes_the_original_request_to_miranda(monkeypatch):
    received = []
    monkeypatch.setitem(
        coco.TOOL_HANDLERS, "miranda", lambda args: received.append(args) or {"answer": "ok"}
    )

    coco._run_miranda_route(
        "コーラという語を含むtweet",
        [],
        {"tool_calls": [{"function": {"name": "miranda", "arguments": '{"request": "tweets about cola"}'}}]},
    )

    assert received == [{"request": "コーラという語を含むtweet"}]
