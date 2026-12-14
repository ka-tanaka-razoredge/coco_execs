"""Tests for stopping an /ask request with POST /cancel (stop button)."""

from unittest.mock import MagicMock, patch

import pytest

import coco


def llm_reply(content: str = "", tool_call: dict | None = None) -> dict:
    message = {"role": "assistant", "content": content}
    if tool_call is not None:
        message["tool_calls"] = [tool_call]
    return {"choices": [{"message": message}]}


WEB_SEARCH_CALL = {
    "id": "call_1",
    "type": "function",
    "function": {"name": "web_search", "arguments": '{"query": "news"}'},
}


@pytest.fixture(autouse=True)
def plain_ask(monkeypatch):
    monkeypatch.setattr(coco, "retrieve_knowledge", lambda query: [])
    monkeypatch.setattr(coco, "match_prompt_skill", lambda query: None)
    coco._cancel_events.clear()
    yield
    coco._cancel_events.clear()


def test_cancel_before_ask_starts_skips_the_llm():
    coco.cancel(coco.CancelRequest(request_id="r1"))

    with patch("coco._call_llm") as llm:
        result = coco.ask(coco.AskRequest(query="hello", request_id="r1"))

    assert result["cancelled"] is True
    llm.assert_not_called()


def test_cancel_during_llm_call_skips_the_tool():
    handler = MagicMock(return_value={"rows": []})

    def reply_after_stop(messages, tools=None):
        coco.cancel(coco.CancelRequest(request_id="r2"))
        return llm_reply(tool_call=WEB_SEARCH_CALL)

    with (
        patch.dict(coco.TOOL_HANDLERS, {"web_search": handler}),
        patch("coco._call_llm", side_effect=reply_after_stop) as llm,
    ):
        result = coco.ask(coco.AskRequest(query="ニュースを調べて", request_id="r2"))

    assert result["cancelled"] is True
    handler.assert_not_called()
    assert llm.call_count == 1


def test_cancel_of_another_request_does_not_stop_this_one():
    coco.cancel(coco.CancelRequest(request_id="other"))

    with patch("coco._call_llm", return_value=llm_reply("こんにちは")):
        result = coco.ask(coco.AskRequest(query="hello", request_id="r3"))

    assert result == {"answer": "こんにちは"}


def test_ask_without_request_id_still_works():
    with patch("coco._call_llm", return_value=llm_reply("こんにちは")):
        result = coco.ask(coco.AskRequest(query="hello"))

    assert result == {"answer": "こんにちは"}


def test_finished_request_forgets_its_cancel_event():
    with patch("coco._call_llm", return_value=llm_reply("こんにちは")):
        coco.ask(coco.AskRequest(query="hello", request_id="r4"))

    assert "r4" not in coco._cancel_events


def test_old_cancel_events_are_dropped(monkeypatch):
    coco.cancel_event_for("stale")
    monkeypatch.setattr(coco.time, "time", lambda: 10**12)

    coco.cancel_event_for("fresh")

    assert "stale" not in coco._cancel_events
    assert "fresh" in coco._cancel_events
