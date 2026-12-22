"""Tests for Kyoko (Coco's agent for Database real_map; Nabiki is its agent for finance)."""

import json
from unittest.mock import MagicMock

import pytest

import coco
from tools.kyoko import agent as kyoko
from tools.kyoko.tools import query_real_map as real_map


# ---------- Coco との関係 ----------

def test_coco_sees_only_kyoko():
    names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
    assert names.count("kyoko") == 1
    # query_real_map と Nabiki は Kyoko のツールなので、Coco の LLM 呼び出しには渡さない
    assert "query_real_map" not in names
    assert "nabiki" not in names
    assert "kyoko" in coco.TOOL_HANDLERS
    assert "kyoko" in coco.ANSWERING_AGENTS
    assert not hasattr(coco, "run_kyoko_react")


def test_kyoko_gets_query_real_map_and_nabiki():
    assert kyoko.KYOKO_OWN_TOOL_NAMES == {"query_real_map", "nabiki", "list_kyoko_tools"}


def test_kyoko_knowledge_is_not_in_coco_rag():
    sources = [doc["_source"] for doc in coco.load_local_knowledge()]
    assert not [source for source in sources if source.startswith("tools/kyoko/")]


def test_tools_command_passes_request_to_kyoko_without_coco_llm(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    requests = []

    def fake_kyoko(args):
        requests.append(args["request"])
        return kyoko._response("タグは online_service です", [])

    monkeypatch.setitem(coco.TOOL_HANDLERS, "kyoko", fake_kyoko)

    result = coco.ask(coco.AskRequest(query="/tools kyoko 仰木 のタグを教えて"))

    assert requests == ["仰木 のタグを教えて"]
    assert result["answer"] == "タグは online_service です"


def test_tools_command_passes_request_to_nabiki_without_kyoko_or_coco_llm(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    monkeypatch.setattr(kyoko, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    requests = []

    def fake_nabiki(args):
        requests.append(args["request"])
        return {"answer": "https://www.oanda.jp/example", "tool_results": []}

    monkeypatch.setitem(coco.TOOL_HANDLERS, "nabiki", fake_nabiki)

    result = coco.ask(coco.AskRequest(query="/tools nabiki ドル円の Order Book"))

    assert requests == ["ドル円の Order Book"]
    assert result["answer"] == "https://www.oanda.jp/example"
    assert result["tools"] == ["nabiki"]


def test_nabiki_handler_calls_nabiki_agent(monkeypatch):
    from tools.kyoko.tools.nabiki import agent as nabiki

    monkeypatch.setattr(nabiki, "call_llm", lambda messages, tools=None: {"content": "URL です"})

    result = coco.execute_tool("nabiki", {"request": "Order Book"})

    assert result == {"answer": "URL です", "tool_results": []}


def test_nabiki_is_listed_after_miranda_agents(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/tools"))

    descendants = [card["name"] for card in result["descendant_cards"]]
    # Miranda 直属の agent の後 (その後に Shiki 直属の Rachael が続く)
    assert descendants[descendants.index("yukari") + 1] == "nabiki"
    nabiki_card = result["descendant_cards"][descendants.index("nabiki")]
    assert nabiki_card["description"] == kyoko.NABIKI_TOOL_SPEC["function"]["description"]
    assert "nabiki" not in [card["name"] for card in result["tool_cards"]]


# ---------- プロンプト ----------

def test_system_prompt_is_kyoko_md_and_knowledge(monkeypatch, tmp_path):
    configurations = tmp_path / "configurations"
    knowledge = configurations / "knowledge"
    knowledge.mkdir(parents=True)
    (configurations / "KYOKO.md").write_text("# Kyoko\n", encoding="utf-8")
    (knowledge / "kyoko.yaml").write_text("title: real_map\n", encoding="utf-8")
    (knowledge / "kyoko.yaml:Zone.Identifier").write_text("[ZoneTransfer]\n", encoding="utf-8")
    monkeypatch.setattr(kyoko, "CONFIGURATIONS_DIR", configurations)
    monkeypatch.setattr(kyoko, "CONFIGURATION_FILE", configurations / "KYOKO.md")
    monkeypatch.setattr(kyoko, "KNOWLEDGE_DIR", knowledge)

    prompt = kyoko.build_system_prompt()

    assert prompt.startswith("# Kyoko")
    assert "## 知識\n<!-- knowledge/kyoko.yaml -->\ntitle: real_map" in prompt
    assert "ZoneTransfer" not in prompt


def test_kyoko_md_is_the_real_configuration():
    assert kyoko.build_system_prompt().startswith("# Kyoko")


# ---------- query_real_map ----------

@pytest.mark.parametrize("query", ["DELETE FROM t", "SELECT 1; DROP TABLE t", "", "update t set a=1"])
def test_query_real_map_rejects_write_and_multi_statement(query):
    with pytest.raises(ValueError):
        real_map.query_real_map(query)


def set_credentials(monkeypatch):
    monkeypatch.setenv("REALMAP_USER", "u")
    monkeypatch.setenv("REALMAP_PASSWORD", "p")
    monkeypatch.delenv("REALMAP_DATABASE", raising=False)


def fake_connection(monkeypatch, cursor):
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    connect = MagicMock(return_value=connection)
    set_credentials(monkeypatch)
    monkeypatch.setattr(real_map.pymysql, "connect", connect)
    return connection, connect


def test_query_real_map_uses_realmap_credentials(monkeypatch):
    cursor = MagicMock()
    cursor.fetchmany.return_value = [{"a": 1}]
    _, connect = fake_connection(monkeypatch, cursor)

    result = real_map.query_real_map("SELECT 1;")

    kwargs = connect.call_args.kwargs
    assert (kwargs["host"], kwargs["port"]) == ("192.168.10.7", 3306)
    assert (kwargs["user"], kwargs["password"]) == ("u", "p")
    cursor.execute.assert_called_once_with("SELECT 1")
    assert result == {"rows": [{"a": 1}], "row_count": 1, "truncated": False}


def test_query_real_map_sql_error_returns_query_and_schema_hint(monkeypatch):
    cursor = MagicMock()
    cursor.execute.side_effect = real_map.pymysql.err.OperationalError(
        1054, "Unknown column 'caption' in 'field list'"
    )
    connection, _ = fake_connection(monkeypatch, cursor)

    result = real_map.query_real_map("SELECT caption FROM tag")

    assert "Unknown column" in result["error"]
    assert result["tool_name"] == "query_real_map"
    assert result["query"] == "SELECT caption FROM tag"
    assert "tag(id, value" in result["hint"]
    connection.close.assert_called_once()


# ---------- Kyoko の ReAct ----------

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

    monkeypatch.setattr(kyoko, "call_llm", fake_call_llm)
    return calls


def test_llm_fixes_sql_after_error_and_answers(monkeypatch):
    calls = fake_llm(
        monkeypatch,
        [
            tool_call("query_real_map", {"query": "SELECT caption FROM tag"}, "call_1"),
            tool_call("query_real_map", {"query": "SELECT value FROM tag"}, "call_2"),
            {"content": "タグは online_service です"},
        ],
    )
    error = {"tool_name": "query_real_map", "error": "Unknown column 'caption'", "hint": "schema"}
    rows = {"rows": [{"value": "online_service"}], "row_count": 1, "truncated": False}
    results = iter([error, rows])
    queries = []

    def fake_query(query):
        queries.append(query)
        return next(results)

    monkeypatch.setitem(kyoko.KYOKO_OWN_TOOL_HANDLERS, "query_real_map", lambda args: fake_query(args["query"]))

    result = kyoko.run_kyoko("タグを教えて")

    assert result["answer"] == "タグは online_service です"
    assert result["tool_results"] == [error, rows]
    assert queries == ["SELECT caption FROM tag", "SELECT value FROM tag"]
    # SQL のエラーは tool メッセージとして LLM に見せる
    assert "Unknown column" in calls[1][0][-1]["content"]
    assert calls[0][1] == kyoko.KYOKO_OWN_TOOL_LIST


def test_last_step_has_no_tools(monkeypatch):
    replies = [tool_call("query_real_map", {"query": "SELECT 1"}, f"call_{i}") for i in range(3)]
    calls = fake_llm(monkeypatch, replies + [{"content": "答え"}])
    monkeypatch.setitem(
        kyoko.KYOKO_OWN_TOOL_HANDLERS,
        "query_real_map",
        lambda args: {"rows": [], "row_count": 0, "truncated": False},
    )

    result = kyoko.run_kyoko("何か")

    assert result["answer"] == "答え"
    assert len(calls) == kyoko.MAX_KYOKO_TOOL_STEPS == 4
    assert calls[-1][1] is None


def test_nabiki_answer_is_returned_as_is_with_the_original_request(monkeypatch):
    # Kyoko の LLM が書き写した request (崩れていることがある) ではなく、元の依頼文を Nabiki に渡す
    calls = fake_llm(monkeypatch, [tool_call("nabiki", {"request": "USDJPY order"})])
    requests = []

    def fake_nabiki(request):
        requests.append(request)
        return {"answer": "https://www.oanda.jp/example", "tool_results": []}

    monkeypatch.setattr(kyoko, "run_nabiki", fake_nabiki)

    result = kyoko.run_kyoko("ドル円の Order Book を見たい")

    assert requests == ["ドル円の Order Book を見たい"]
    assert result["answer"] == "https://www.oanda.jp/example"
    # Nabiki の答えを Kyoko の LLM でまとめ直さない
    assert len(calls) == 1


def test_missing_credentials_are_answered_without_retry(monkeypatch):
    calls = fake_llm(monkeypatch, [tool_call("query_real_map", {"query": "SHOW TABLES"})])
    monkeypatch.delenv("REALMAP_USER", raising=False)
    monkeypatch.delenv("REALMAP_PASSWORD", raising=False)

    result = kyoko.run_kyoko("テーブル一覧")

    assert "接続設定がありません" in result["answer"]
    assert "REALMAP_USER" in result["answer"]
    assert len(calls) == 1


def test_connection_failure_is_answered_without_retry(monkeypatch):
    calls = fake_llm(monkeypatch, [tool_call("query_real_map", {"query": "SHOW TABLES"})])
    set_credentials(monkeypatch)

    def refuse(**kwargs):
        raise real_map.pymysql.err.OperationalError(2003, "Can't connect to MySQL server")

    monkeypatch.setattr(real_map.pymysql, "connect", refuse)

    result = kyoko.run_kyoko("テーブル一覧")

    assert "接続できませんでした" in result["answer"]
    assert len(calls) == 1


def test_unknown_tool_is_returned_as_error(monkeypatch):
    calls = fake_llm(monkeypatch, [tool_call("kyoko", {"query": "SHOW TABLES"}), {"content": "答えられません"}])

    result = kyoko.run_kyoko("テーブル一覧")

    assert result["answer"] == "答えられません"
    assert "Only these tools can be used" in result["tool_results"][0]["error"]
    assert calls[1][0][-1]["role"] == "tool"


def test_empty_request_is_rejected():
    with pytest.raises(ValueError):
        kyoko.run_kyoko(" ")


# ---------- list_kyoko_tools (Miranda の list_miranda_tools と同じ) ----------

def test_tools_command_lists_kyoko_tools_by_code_without_second_llm_call(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    calls = fake_llm(monkeypatch, [tool_call("list_kyoko_tools", {})])

    result = coco.ask(coco.AskRequest(query="/tools kyoko list your tools"))

    assert len(calls) == 1
    assert result["answer"] == (
        "Kyoko のツール:\n"
        f"- query_real_map: {kyoko.QUERY_REAL_MAP_TOOL_SPEC['function']['description']}\n"
        f"- nabiki: {kyoko.NABIKI_TOOL_SPEC['function']['description']}"
    )
    # 配下の agent は agent_cards、ツールは tool_cards (list_kyoko_tools 自身は出さない)
    assert [card["name"] for card in result["agent_cards"]] == ["nabiki"]
    assert [card["name"] for card in result["tool_cards"]] == ["query_real_map"]
    assert "descendant_cards" not in result


def test_list_kyoko_tools_for_nabiki_without_tools(monkeypatch):
    fake_llm(monkeypatch, [tool_call("list_kyoko_tools", {"agent": "nabiki"})])

    result = kyoko.run_kyoko("Nabiki のツールは?")

    assert result["answer"] == "Nabiki のツール: なし"
    for key in ("agent_cards", "tool_cards"):
        assert key not in result


def test_list_kyoko_tools_rejects_unknown_agent(monkeypatch):
    fake_llm(monkeypatch, [tool_call("list_kyoko_tools", {"agent": "bob"})])

    result = kyoko.run_kyoko("bob のツールは?")

    assert result["answer"] == "agent must be one of: kyoko, nabiki"
