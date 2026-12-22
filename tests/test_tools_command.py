"""Tests for the /tools command (.coco/skills/tools/SKILL.md, handler: tools)."""

import json

import coco


def tool_call_message(name: str, arguments: dict, call_id: str = "call_1") -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }
                    ],
                }
            }
        ]
    }


def text_message(content: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def no_rag(monkeypatch):
    monkeypatch.setattr(coco, "retrieve_knowledge", lambda query: [])
    monkeypatch.setattr(coco, "load_learned_knowledge", lambda: [])


def tool_names(tools) -> list[str]:
    return [tool["function"]["name"] for tool in tools or []]


def test_parse_tools_command():
    assert coco.parse_tools_command("/tools web_search 今日の天気") == (["web_search"], "今日の天気")
    assert coco.parse_tools_command("  /tools web_search , run_shell,web_search\nls -la ") == (
        ["web_search", "run_shell"],
        "ls -la",
    )
    assert coco.parse_tools_command("/tools web_search") == (["web_search"], "")
    assert coco.parse_tools_command("/tools   ") == ([], "")
    assert coco.parse_tools_command("/tools 今日の天気") == ([], "今日の天気")
    assert coco.parse_tools_command("/toolsx web_search x") is None
    assert coco.parse_tools_command("/tools: web_search x") is None
    assert coco.parse_tools_command("/tools:web_search x") is None
    assert coco.parse_tools_command("tools: web_search x") is None


def test_old_trigger_is_plain_chat():
    assert coco.match_prompt_skill("tools: web_search x") is None


def test_ask_uses_only_named_tools(monkeypatch):
    no_rag(monkeypatch)
    calls = []
    responses = iter(
        [
            tool_call_message("web_search", {"query": "python latest"}),
            tool_call_message("run_shell", {"command": "python3 --version"}, "call_2"),
            text_message("最新は 3.14、手元は 3.10 です"),
        ]
    )

    def fake_llm(messages, tools=None):
        calls.append((messages, tools))
        return next(responses)

    executed = []
    monkeypatch.setattr(coco, "call_llm", fake_llm)
    monkeypatch.setattr(
        coco, "execute_tool", lambda name, args: executed.append((name, args)) or {"ok": name}
    )

    result = coco.ask(coco.AskRequest(query="/tools web_search, run_shell Python を比べて"))

    # run_shell は指定されていても、実行前にユーザーの確認を挟む
    assert result["skill"] == "tools"
    assert result["tools"] == ["web_search", "run_shell"]
    assert result["tool"] == "run_shell"
    assert result["confirmation"]["script"] == "python3 --version"
    assert executed == [("web_search", {"query": "python latest"})]
    assert len(result["tool_results"]) == 2
    assert result["tool_results"][-1]["pending_confirmation"] is True

    confirmed = coco.confirm(coco.ConfirmRequest(id=result["confirmation"]["id"], approved=True))

    assert confirmed["answer"] == "最新は 3.14、手元は 3.10 です"
    assert executed == [
        ("web_search", {"query": "python latest"}),
        ("run_shell", {"command": "python3 --version"}),
    ]
    assert confirmed["tool"] == "run_shell"
    assert len(confirmed["tool_results"]) == 2
    # 確認後は結果から答えさせるだけで、続けてツールを呼ばせない
    assert calls[-1][1] is None
    first_messages, first_tools = calls[0]
    assert tool_names(first_tools) == ["web_search", "run_shell"]
    assert "web_search, run_shell" in first_messages[0]["content"]
    assert first_messages[-1] == {"role": "user", "content": "Python を比べて"}


def test_tool_not_named_is_refused(monkeypatch):
    no_rag(monkeypatch)
    responses = iter(
        [
            tool_call_message("run_shell", {"command": "rm -rf /tmp/x"}),
            text_message("web_search だけで答えます"),
        ]
    )
    seen = []

    def fake_llm(messages, tools=None):
        seen.append(messages)
        return next(responses)

    monkeypatch.setattr(coco, "call_llm", fake_llm)
    monkeypatch.setattr(coco, "execute_tool", lambda *a: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/tools web_search 何か調べて"))

    assert result["answer"] == "web_search だけで答えます"
    assert "Only these tools" in result["tool_results"][0]["error"]
    assert seen[1][-1]["role"] == "tool"


def test_nudges_once_when_model_skips_tools(monkeypatch):
    no_rag(monkeypatch)
    responses = iter(
        [
            text_message("たぶん晴れです"),
            tool_call_message("web_search", {"query": "東京 天気"}),
            text_message("晴れです (検索結果より)"),
        ]
    )
    calls = []

    def fake_llm(messages, tools=None):
        calls.append(messages)
        return next(responses)

    monkeypatch.setattr(coco, "call_llm", fake_llm)
    monkeypatch.setattr(coco, "execute_tool", lambda name, args: {"results": ["晴れ"]})

    result = coco.ask(coco.AskRequest(query="/tools web_search 東京の天気"))

    assert result["answer"] == "晴れです (検索結果より)"
    assert "web_search" in calls[1][-1]["content"]
    assert result["tool"] == "web_search"


def test_unknown_tool_lists_available_without_llm(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/tools web_search, nope 何か"))

    assert result["status"] == "error"
    assert "nope" in result["answer"]
    assert "web_search" in result["answer"].split("使えるツール:")[1]


def test_missing_prompt_shows_usage(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    for query in ("/tools web_search", "/tools", "/tools\nweb_search"):
        result = coco.ask(coco.AskRequest(query=query))
        assert result["status"] == "error"
        assert "使い方" in result["answer"]


def test_no_tool_name_lists_available_tools(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    for query in ("/tools", "/tools   ", "/tools 今日の天気"):
        result = coco.ask(coco.AskRequest(query=query))
        assert result["status"] == "error"
        assert "使い方" in result["answer"]
        assert "web_search" in result["answer"].split("使えるツール:")[1]


def test_tool_list_has_cards_for_every_available_tool(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    available = coco._available_tool_lists()
    direct_agents = ["miranda", "shiki", "sitri", "kyoko", "daz", "trix"]
    descendant_agents = ["hideko", "andy", "yukari", "nabiki", "rachael"]

    for query in ("/tools", "/tools web_search, nope 何か"):
        result = coco.ask(coco.AskRequest(query=query))
        # 3 段: Coco 直属の agent (この順) / Coco のツール (名前順) / 孫以下の agent
        assert [card["name"] for card in result["agent_cards"]] == direct_agents
        assert [card["name"] for card in result["tool_cards"]] == sorted(
            name for name in available if name not in direct_agents + descendant_agents
        )
        assert [card["name"] for card in result["descendant_cards"]] == descendant_agents
        miranda = result["agent_cards"][0]
        assert miranda["description"] == available["miranda"]["function"]["description"]


def test_usage_without_list_has_no_cards(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/tools web_search"))

    for key in coco.TOOL_CARD_GROUPS:
        assert key not in result


def test_daz_tool_hands_off_to_daz_agent(monkeypatch):
    no_rag(monkeypatch)
    monkeypatch.setattr(
        coco, "call_llm", lambda messages, tools=None: tool_call_message("daz", {"request": "rewritten"})
    )
    handed = []

    def fake_daz(request):
        handed.append(request)
        return {"tool": "get_daz_scene_info", "answer": "ノードは 3 個です"}

    monkeypatch.setattr(coco, "run_daz", fake_daz)

    result = coco.ask(coco.AskRequest(query="/tools daz, web_search シーンを見て"))

    assert result["answer"] == "ノードは 3 個です"
    assert result["skill"] == "tools"
    assert handed == ["シーンを見て"]
