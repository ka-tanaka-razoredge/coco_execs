"""Tests for Andy (Miranda's agent for the razoredge database)."""

import json

import pytest
import requests

import coco
from tools.miranda import agent as miranda
from tools.miranda.tools.andy import agent as andy


@pytest.fixture(autouse=True)
def no_schema(monkeypatch):
    monkeypatch.setattr(andy, "_schema_cache", "")


def test_registered_as_miranda_tool():
    names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
    # Coco の LLM 呼び出しには渡さず、Miranda の LLM 呼び出しにだけ渡す
    assert "andy" not in names
    assert "andy" in miranda.MIRANDA_OWN_TOOL_NAMES
    assert "andy" in miranda.MIRANDA_TOOL_HANDLERS


def test_writes_sql_runs_it_and_answers(monkeypatch):
    replies = iter([json.dumps({"query": "SELECT name FROM bottles LIMIT 1"}), "bottle は a です。"])
    llm_calls = []

    def fake_call_llm(messages, json_mode=False):
        llm_calls.append((messages, json_mode))
        return next(replies)

    queries = []
    monkeypatch.setattr(andy, "call_llm", fake_call_llm)
    monkeypatch.setattr(andy, "query_razor_edge", lambda q: queries.append(q) or [{"name": "a"}])

    result = andy.andy("bottles を1件")

    assert result == {
        "answer": "bottle は a です。",
        "query": "SELECT name FROM bottles LIMIT 1",
        "rows": [{"name": "a"}],
    }
    assert queries == ["SELECT name FROM bottles LIMIT 1"]
    assert [json_mode for _, json_mode in llm_calls] == [True, False]
    assert '[{"name": "a"}]' in llm_calls[1][0][-1]["content"]


def test_retries_once_with_error_when_query_fails(monkeypatch):
    replies = iter(
        [
            json.dumps({"query": "SELECT nope FROM bottles"}),
            json.dumps({"query": "SELECT name FROM bottles"}),
            "答え",
        ]
    )
    seen = []

    def fake_call_llm(messages, json_mode=False):
        seen.append([m["content"] for m in messages])
        return next(replies)

    def fake_query(q):
        if "nope" in q:
            raise requests.HTTPError("Unknown column 'nope'")
        return []

    monkeypatch.setattr(andy, "call_llm", fake_call_llm)
    monkeypatch.setattr(andy, "query_razor_edge", fake_query)

    result = andy.andy("q")

    assert result["query"] == "SELECT name FROM bottles"
    assert "Unknown column 'nope'" in seen[1][-1]


def test_empty_question_is_rejected():
    with pytest.raises(ValueError):
        andy.andy("  ")


def test_schema_failure_does_not_stop_prompt(monkeypatch):
    monkeypatch.setattr(andy, "_schema_cache", None)

    def failing_query(q):
        raise requests.HTTPError("401")

    monkeypatch.setattr(andy, "query_razor_edge", failing_query)
    prompt = andy.build_system_prompt()
    assert prompt.startswith("# Andy")
    assert "information_schema.columns" in prompt  # ANDY.md の文言
    assert "## カラム" not in prompt


def test_schema_is_formatted_one_line_per_table():
    result = {
        "results": [
            {"columns": {"TABLE_NAME": "sailing_ships", "COLUMN_NAME": "sailing_ship_id", "DATA_TYPE": "int"}},
            {"columns": {"TABLE_NAME": "sailing_ships", "COLUMN_NAME": "name", "DATA_TYPE": "text"}},
            {"columns": {"TABLE_NAME": "sports", "COLUMN_NAME": "sport_id", "DATA_TYPE": "int"}},
        ]
    }
    assert andy.format_schema(result) == (
        "sailing_ships: sailing_ship_id int, name text\nsports: sport_id int"
    )


def test_schema_is_not_truncated(monkeypatch):
    many = {
        "results": [
            {"columns": {"TABLE_NAME": f"t{i}", "COLUMN_NAME": f"c{i}", "DATA_TYPE": "text"}}
            for i in range(2000)
        ]
    }
    monkeypatch.setattr(andy, "_schema_cache", None)
    monkeypatch.setattr(andy, "query_razor_edge", lambda q: many)
    schema = andy.get_schema()
    assert schema.endswith("t1999: c1999 text")


def test_unknown_schema_shape_falls_back_to_json():
    assert andy.format_schema({"rows": [1, 2]}) == '{"rows": [1, 2]}'


def test_andy_md_reads_braced_key_as_column():
    assert "`key = '値'`" in andy.build_system_prompt()


def test_knowledge_is_in_system_prompt():
    prompt = andy.build_system_prompt()
    assert "## テーブルとカラムの意味" in prompt
    assert "knowledge/razoredge.yaml" in prompt
    assert "名前で探すときはこのカラムを使う" in prompt


def test_knowledge_reads_only_known_suffixes(tmp_path, monkeypatch):
    (tmp_path / "a.yaml").write_text("a: 1", encoding="utf-8")
    (tmp_path / "b.md").write_text("# b", encoding="utf-8")
    (tmp_path / "a.yaml:Zone.Identifier").write_text("[ZoneTransfer]", encoding="utf-8")
    monkeypatch.setattr(andy, "KNOWLEDGE_DIR", tmp_path)
    monkeypatch.setattr(andy, "CONFIGURATIONS_DIR", tmp_path)
    assert andy.load_knowledge() == "<!-- a.yaml -->\na: 1\n\n<!-- b.md -->\n# b"
