"""Tests for Rachael (Shiki's agent for knowledge about AI Agent Systems; reads wiki_it ai_agent.index)."""

import json
from unittest.mock import MagicMock
from xmlrpc.client import ProtocolError

import pytest

import coco
from tools.shiki import agent as shiki
from tools.shiki.tools.rachael import agent as rachael
from tools.shiki.tools.rachael.tools import wiki_it_reader as reader


def tool_call(name, args, call_id="call_1"):
    return {
        "content": "",
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        ],
    }


def fake_llm(monkeypatch, module, replies):
    calls = []
    replies = iter(replies)

    def fake_call_llm(messages, tools=None):
        calls.append((list(messages), tools))
        return next(replies)

    monkeypatch.setattr(module, "call_llm", fake_call_llm)
    return calls


@pytest.fixture(autouse=True)
def empty_knowledge(monkeypatch, tmp_path):
    """本物の knowledge に当たらないよう、空の knowledge にする (knowledge を使うテストは中身を書く)。"""
    knowledge_dir = tmp_path / "knowledge"
    knowledge_dir.mkdir()
    monkeypatch.setattr(rachael, "_knowledge_reader", rachael.KnowledgeReader(knowledge_dir))
    return knowledge_dir


@pytest.fixture
def wiki(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(reader, "_client", client)
    return client


# ---------- Rachael ----------

def test_tool_spec_takes_request():
    assert rachael.TOOL_SPEC["function"]["name"] == "rachael"
    assert rachael.TOOL_SPEC["function"]["parameters"]["required"] == ["request"]
    assert rachael.RACHAEL_OWN_TOOL_NAMES == {"get_wiki_it_page", "get_wiki_it_attachment"}


def test_prompt_is_rachael_md_with_the_reading_scope():
    prompt = rachael.build_system_prompt()
    assert prompt.startswith("# Rachael")
    assert "ai_agent.index" in prompt


def test_reads_ai_agent_index_and_answers(monkeypatch, wiki):
    wiki.get_page.return_value = "====== AI Agent ======"
    calls = fake_llm(
        monkeypatch,
        rachael,
        [tool_call("get_wiki_it_page", {"page": "ai_agent.index"}), {"content": " AI Agent です "}],
    )

    result = rachael.run_rachael("AI Agent とは?")

    assert result == {"answer": "AI Agent です", "tool_results": ["====== AI Agent ======"]}
    wiki.get_page.assert_called_once_with("ai_agent.index")
    assert calls[0][1] == rachael.RACHAEL_OWN_TOOL_LIST
    assert "AI Agent" in calls[1][0][-1]["content"]


def test_knowledge_hit_is_answered_without_tools_or_wiki(monkeypatch, wiki, empty_knowledge):
    (empty_knowledge / "spec.md").write_text(
        "# Tools\n\n## なぜ成り立つのか\n\n- Agent を Agent たらしめているのは、担当を持つ unit であること。\n",
        encoding="utf-8",
    )
    calls = fake_llm(monkeypatch, rachael, [{"content": " 担当を持つ unit です "}])

    result = rachael.run_rachael("AgentをAgentたらしめているのは?")

    assert result["answer"] == "担当を持つ unit です"
    assert len(calls) == 1
    messages, tools = calls[0]
    assert tools is None
    # 当たった行は system に入れる (user に入れると Masker が「…」をプレースホルダにする)
    assert messages[-1] == {"role": "user", "content": "AgentをAgentたらしめているのは?"}
    assert "担当を持つ unit であること" in messages[0]["content"]
    assert "担当を持つ unit であること" in result["tool_results"][0]
    wiki.get_page.assert_not_called()


def test_knowledge_search_returns_only_the_best_lines(empty_knowledge):
    (empty_knowledge / "spec.md").write_text(
        "# Tools\n\n## なぜ成り立つのか\n\n"
        "- Agent を Agent たらしめているのは、担当を持つ unit であること。\n"
        "- Tool Calling は、その unit が持てる能力。\n",
        encoding="utf-8",
    )

    hits = rachael.search_knowledge("AgentをAgentたらしめているのは?")

    assert hits == "## Tools > なぜ成り立つのか (spec.md)\n- Agent を Agent たらしめているのは、担当を持つ unit であること。"


def test_knowledge_below_the_minimum_points_is_not_a_hit(empty_knowledge):
    # 見出しの「Agent」だけ (3 点) では当たりにしない
    (empty_knowledge / "spec.md").write_text("# Tool が 0 件の Agent\n\n- Nabiki は Tool を持たない。\n", encoding="utf-8")

    assert rachael.search_knowledge("AI Agent の Actors は?") is None


def test_knowledge_miss_reads_the_wiki(monkeypatch, wiki, empty_knowledge):
    (empty_knowledge / "spec.md").write_text("# Windows\n\nshortcut を置く\n", encoding="utf-8")
    wiki.get_page.return_value = "====== AI Agent ======"
    calls = fake_llm(
        monkeypatch,
        rachael,
        [tool_call("get_wiki_it_page", {"page": "ai_agent.index"}), {"content": "AI Agent です"}],
    )

    result = rachael.run_rachael("AI Agent とは?")

    assert result["answer"] == "AI Agent です"
    assert calls[0][1] == rachael.RACHAEL_OWN_TOOL_LIST
    wiki.get_page.assert_called_once_with("ai_agent.index")


def test_missing_page_is_an_error_for_the_llm(monkeypatch, wiki):
    wiki.get_page.return_value = ""
    calls = fake_llm(monkeypatch, rachael, [tool_call("get_wiki_it_page", {"page": "nope"}), {"content": "ない"}])

    result = rachael.run_rachael("nope")

    assert result["tool_results"][0]["error"] == "page not found: nope"
    assert "page not found" in calls[1][0][-1]["content"]


def test_html_attachment_is_read_as_plain_text(wiki):
    wiki.get_attachment.return_value = (
        b"<html><head><style>p{}</style><script>x()</script></head><body><p>Web search</p></body></html>"
    )

    text = rachael.run_tool("get_wiki_it_attachment", {"media": "{{ :coco_web_search.html |}}"})

    assert text == "Web search"
    wiki.get_attachment.assert_called_once_with("coco_web_search.html")


def test_images_are_not_read(wiki):
    result = rachael.run_tool("get_wiki_it_attachment", {"media": ":pasted:20261203-222606.png"})

    assert "not a text file" in result["error"]
    wiki.get_attachment.assert_not_called()


def test_connection_error_is_the_answer_without_asking_the_llm_again(monkeypatch, wiki):
    wiki.get_page.side_effect = ProtocolError("url", 401, "Unauthorized", {})
    calls = fake_llm(monkeypatch, rachael, [tool_call("get_wiki_it_page", {"page": "ai_agent.index"})])

    result = rachael.run_rachael("AI Agent とは?")

    assert len(calls) == 1
    assert "権限がありません" in result["answer"]


def test_missing_settings_are_a_user_message(monkeypatch):
    monkeypatch.setattr(reader, "_client", None)
    for name in ("WIKI_IT_URL", "WIKI_IT_USER", "WIKI_IT_PASSWORD"):
        monkeypatch.delenv(name, raising=False)

    result = rachael.run_tool("get_wiki_it_page", {"page": "ai_agent.index"})

    assert result["error_type"] == "RachaelUserMessage"


def test_last_step_has_no_tools(monkeypatch, wiki):
    wiki.get_page.return_value = "page"
    replies = [tool_call("get_wiki_it_page", {"page": "ai_agent.index"})] * (rachael.MAX_STEPS - 1)
    calls = fake_llm(monkeypatch, rachael, [*replies, {"content": "まとめ"}])

    result = rachael.run_rachael("AI Agent とは?")

    assert result["answer"] == "まとめ"
    assert calls[-1][1] is None


def test_empty_request_is_rejected():
    with pytest.raises(ValueError):
        rachael.run_rachael("  ")


# ---------- Shiki との関係 ----------

def test_shiki_passes_the_original_request_to_rachael_and_returns_its_answer(monkeypatch):
    calls = fake_llm(monkeypatch, shiki, [tool_call("rachael", {"request": "rewritten"})])
    requests = []

    def fake_rachael(request):
        requests.append(request)
        return {"answer": "Rachael の答え", "tool_results": []}

    monkeypatch.setattr(shiki, "run_rachael", fake_rachael)

    result = shiki.run_shiki(" Agent Host とは? ")

    assert requests == ["Agent Host とは?"]
    # Rachael の答えを Shiki の LLM でまとめ直さない
    assert len(calls) == 1
    assert result["answer"] == "Rachael の答え"
    assert result["tool"] == "shiki"


def test_list_shiki_tools_for_rachael(monkeypatch):
    fake_llm(monkeypatch, shiki, [tool_call("list_shiki_tools", {"agent": "rachael"})])

    result = shiki.run_shiki("Rachael のツールは?")

    assert [card["name"] for card in result["tool_cards"]] == ["get_wiki_it_page", "get_wiki_it_attachment"]
    assert "agent_cards" not in result
    assert result["answer"].startswith("Rachael のツール:\n- get_wiki_it_page: ")


# ---------- Coco との関係 ----------

def test_coco_does_not_see_rachael():
    names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
    assert "rachael" not in names
    assert "rachael" in coco.TOOL_HANDLERS


def test_tools_command_passes_request_to_rachael_without_shiki_or_coco_llm(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(shiki, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    requests = []

    def fake_rachael(args):
        requests.append(args["request"])
        return {"answer": "Agent Host は…", "tool_results": []}

    monkeypatch.setitem(coco.TOOL_HANDLERS, "rachael", fake_rachael)

    result = coco.ask(coco.AskRequest(query="/tools rachael Agent Host とは?"))

    assert requests == ["Agent Host とは?"]
    assert result["answer"] == "Agent Host は…"
    assert result["tools"] == ["rachael"]


def test_rachael_handler_calls_rachael_agent(monkeypatch):
    monkeypatch.setattr(rachael, "call_llm", lambda messages, tools=None: {"content": "知見です"})

    result = coco.execute_tool("rachael", {"request": "AI Agent"})

    assert result == {"answer": "知見です", "tool_results": []}


def test_rachael_is_listed_after_nabiki(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/tools"))

    descendants = [card["name"] for card in result["descendant_cards"]]
    assert descendants[-2:] == ["nabiki", "rachael"]
    assert result["descendant_cards"][-1]["description"] == rachael.TOOL_SPEC["function"]["description"]
