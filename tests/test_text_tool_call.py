import json
import unittest
from unittest.mock import patch

import coco

SCRIPT = "(function(){ var ok = App.getContentMgr().openFile(\"x.duf\", true); return {loaded: ok}; })()"
TEXT_CALL = json.dumps(
    {"name": "modify_daz_scene", "parameters": {"script": SCRIPT, "summary": "G8F を追加します。"}},
    ensure_ascii=False,
)


def llm_reply(content="", tool_call=None):
    message = {"role": "assistant", "content": content}
    if tool_call:
        message["tool_calls"] = [tool_call]
    return {"choices": [{"message": message}]}


def recovered(content):
    return coco.recover_text_tool_call({"role": "assistant", "content": content})


class RecoverTextToolCallTests(unittest.TestCase):
    def test_json_tool_call_in_content_becomes_a_tool_call(self):
        for content in [TEXT_CALL, f"```json\n{TEXT_CALL}\n```", json.dumps({"type": "function", "function": json.loads(TEXT_CALL)})]:
            with self.subTest(content=content[:20]):
                message = recovered(content)
                call = message["tool_calls"][0]["function"]
                self.assertEqual(call["name"], "modify_daz_scene")
                self.assertEqual(json.loads(call["arguments"])["script"], SCRIPT)
                self.assertEqual(message["content"], "")

    def test_arguments_as_string(self):
        message = recovered(json.dumps({"name": "get_daz_scene_info", "arguments": "{}"}))
        self.assertEqual(message["tool_calls"][0]["function"]["name"], "get_daz_scene_info")

    def test_ordinary_answers_are_left_alone(self):
        for content in [
            "G8F を追加しました。",
            '{"name": "unknown_tool", "parameters": {}}',
            '{"name": "modify_daz_scene", "parameters": {}, "note": "explanation"}',
            '{"loaded": true}',
            "{not json",
            'ノード: {"name": "modify_daz_scene", "parameters": {}}',
        ]:
            with self.subTest(content=content):
                self.assertNotIn("tool_calls", recovered(content))

    def test_real_tool_calls_are_unchanged(self):
        message = {"role": "assistant", "content": TEXT_CALL, "tool_calls": [{"id": "a"}]}
        self.assertIs(coco.recover_text_tool_call(message), message)

    def test_screenshot_case_asks_for_confirmation_instead_of_showing_json(self):
        find = {"id": "c1", "type": "function",
                "function": {"name": "find_daz_content", "arguments": json.dumps({"keyword": "G8F"})}}
        entries = [{"root": "C:/Daz", "folder": "Genesis 8 Female", "file": "Genesis 8 Basic Female.duf"}]
        daz_results = [{"success": True, "result": entries}, {"success": True, "result": {"ok": True}}]
        with (
            patch("coco.call_llm", side_effect=[llm_reply(tool_call=find), llm_reply(TEXT_CALL)]),
            patch("tools.daz.agent.execute_daz_script", side_effect=daz_results),
        ):
            result = coco.ask(coco.AskRequest(query="G8Fを追加して"))
        self.assertEqual(result["confirmation"]["script"], SCRIPT)
        self.assertNotIn('"parameters"', result["answer"])


if __name__ == "__main__":
    unittest.main()
