"""Tests for llm_masking (values are hidden from the LLM and restored in its reply)."""

import json

import coco
from llm_masking import Masker, find_values
from tools.miranda.tools.andy import agent as andy


def test_find_values_in_braces_and_quotes():
    assert find_values("Fetch data that is { name: 仰木 彬 } from sailing_ships") == ["仰木 彬"]
    assert find_values("Fetch data that is { name: '仰木 彬' } from sailing_ships") == ["仰木 彬"]
    assert find_values("{ name: 仰木 彬, team: 近鉄 }") == ["仰木 彬", "近鉄"]
    assert find_values("「仰木 彬」の記事を探して") == ["仰木 彬"]


def test_ascii_values_and_plain_japanese_are_not_masked():
    assert find_values("{ limit: 10, name: 'abc' }") == []
    assert find_values("仰木 彬のデータを取って") == []


def test_masks_user_and_tool_messages_but_not_system():
    messages = [
        {"role": "system", "content": "例: { name: 仰木 彬 }"},
        {"role": "user", "content": "Fetch { name: 仰木 彬 } from sailing_ships"},
        {"role": "tool", "tool_call_id": "1", "content": '[{"name": "仰木 彬"}]'},
    ]
    masker = Masker(messages)
    masked = masker.mask_messages(messages)

    assert masked[0]["content"] == "例: { name: 仰木 彬 }"
    assert masked[1]["content"] == "Fetch { name: <<V1>> } from sailing_ships"
    assert masked[2]["content"] == '[{"name": "<<V1>>"}]'
    assert messages[1]["content"] == "Fetch { name: 仰木 彬 } from sailing_ships"  # 元は変えない


def test_restores_tool_call_arguments_and_content():
    masker = Masker([{"role": "user", "content": "{ name: 仰木 彬 }"}])
    response = {
        "choices": [
            {
                "message": {
                    "content": "<<V1>> は見つかりませんでした",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {
                                "name": "andy",
                                "arguments": json.dumps({"question": "{ name: <<V1>> }"}),
                            },
                        }
                    ],
                }
            }
        ]
    }
    message = masker.unmask_response(response)["choices"][0]["message"]

    assert message["content"] == "仰木 彬 は見つかりませんでした"
    assert json.loads(message["tool_calls"][0]["function"]["arguments"]) == {"question": "{ name: 仰木 彬 }"}


def test_previous_assistant_tool_call_arguments_are_masked_again():
    messages = [
        {"role": "user", "content": "{ name: 仰木 彬 }"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "c1", "function": {"name": "andy", "arguments": '{"question": "仰木 彬"}'}}],
        },
    ]
    masked = Masker(messages).mask_messages(messages)
    assert json.loads(masked[1]["tool_calls"][0]["function"]["arguments"]) == {"question": "<<V1>>"}


def test_coco_call_llm_sends_placeholders_and_returns_values(monkeypatch):
    sent = []

    def fake_call_llm(messages, tools=None):
        sent.append(messages)
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "type": "function",
                                "function": {"name": "andy", "arguments": '{"question": "{ name: <<V1>> }"}'},
                            }
                        ],
                    }
                }
            ]
        }

    monkeypatch.setattr(coco, "_call_llm", fake_call_llm)
    response = coco.call_llm([{"role": "user", "content": "{ name: 仰木 彬 }"}])

    assert "仰木" not in json.dumps(sent, ensure_ascii=False)
    arguments = response["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(arguments) == {"question": "{ name: 仰木 彬 }"}


def test_andy_call_llm_sends_placeholders_and_returns_values(monkeypatch):
    sent = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": '{"query": "SELECT * FROM sailing_ships WHERE name = \'<<V1>>\'"}'}}]}

    def fake_post(url, json=None, timeout=None):
        sent.append(json)
        return FakeResponse()

    monkeypatch.setattr(andy.requests, "post", fake_post)
    content = andy.call_llm([{"role": "user", "content": "Fetch { name: 仰木 彬 } from sailing_ships"}], json_mode=True)

    assert "仰木" not in str(sent)
    assert content == '{"query": "SELECT * FROM sailing_ships WHERE name = \'仰木 彬\'"}'


def test_quotes_around_value_are_masked_too():
    messages = [{"role": "user", "content": "Fetch { name: '仰木 彬' } and 「仰木 彬」"}]
    masked = Masker(messages).mask_messages(messages)
    assert masked[0]["content"] == "Fetch { name: <<V1>> } and <<V1>>"
