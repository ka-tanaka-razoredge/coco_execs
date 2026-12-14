import unittest
from unittest.mock import patch

import coco


def _llm_text(text: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def _llm_tool_call(name: str, arguments: str) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "call_1", "type": "function", "function": {"name": name, "arguments": arguments}}
                    ],
                }
            }
        ]
    }


USER_DOC = {"_source": "knowledge/80000100.yaml", "content": {"くじら": ["郵便局通りの居酒屋", "船中八策"]}}
TOOL_DOC = {"_source": "tools/daz/knowledge/daz.yaml", "content": {"nodes": "get_daz_scene_nodes"}}


@patch.object(coco, "KNOWLEDGE_FIRST_ENABLED", True)
@patch("coco.load_learned_knowledge", return_value=[])
class KnowledgeFirstTests(unittest.TestCase):
    """/ask は、ツールを選ぶ前に coco_execs/knowledge だけで答えられるか試す。"""

    @patch("coco.retrieve_knowledge", return_value=[USER_DOC])
    @patch("coco.call_llm", side_effect=[_llm_text("YES"), _llm_text("郵便局通りの居酒屋で、船中八策があります。")])
    def test_answers_from_knowledge_without_tools(self, call_llm, _retrieve, _learned) -> None:
        response = coco._ask(coco.AskRequest(query="くじら"))

        self.assertEqual(response, {"answer": "郵便局通りの居酒屋で、船中八策があります。", "source": "knowledge"})
        self.assertEqual(call_llm.call_count, 2)
        for call in call_llm.call_args_list:
            self.assertIsNone(call.kwargs.get("tools"))
            self.assertIn("船中八策", call.args[0][0]["content"])

    @patch("coco.retrieve_knowledge", return_value=[USER_DOC])
    @patch(
        "coco.call_llm",
        side_effect=[_llm_text("NO"), _llm_tool_call("shiki", '{"request": "x"}')],
    )
    @patch("coco.TOOL_ROUTES", {"shiki": lambda user_input, messages, msg: {"answer": "routed"}})
    def test_falls_through_to_tools_when_gate_says_no(self, call_llm, _retrieve, _learned) -> None:
        response = coco._ask(coco.AskRequest(query="wiki_it の nginx のページを読んで"))

        self.assertEqual(response, {"answer": "routed"})
        self.assertEqual(call_llm.call_count, 2)
        self.assertIs(call_llm.call_args_list[1].kwargs["tools"], coco.LLM_TOOL_LIST)

    @patch("coco.retrieve_knowledge", return_value=[USER_DOC])
    @patch("coco.call_llm", side_effect=[_llm_text("郵便局通りの居酒屋"), _llm_text("fallback")])
    def test_unclear_verdict_falls_through(self, call_llm, _retrieve, _learned) -> None:
        response = coco._ask(coco.AskRequest(query="くじら"))

        self.assertEqual(response, {"answer": "fallback"})
        self.assertIs(call_llm.call_args_list[1].kwargs["tools"], coco.LLM_TOOL_LIST)

    @patch("coco.retrieve_knowledge", return_value=[USER_DOC])
    @patch("coco.call_llm", side_effect=[{"_error": "boom"}, _llm_text("fallback")])
    def test_llm_error_in_gate_falls_through(self, call_llm, _retrieve, _learned) -> None:
        response = coco._ask(coco.AskRequest(query="くじら"))

        self.assertEqual(response, {"answer": "fallback"})

    @patch("coco.retrieve_knowledge", return_value=[TOOL_DOC])
    @patch("coco.call_llm", side_effect=[_llm_text("fallback")])
    def test_tool_knowledge_alone_skips_the_gate(self, call_llm, _retrieve, _learned) -> None:
        response = coco._ask(coco.AskRequest(query="DAZ のシーンのノード一覧"))

        self.assertEqual(response, {"answer": "fallback"})
        self.assertEqual(call_llm.call_count, 1)

    @patch("coco.retrieve_knowledge", return_value=[USER_DOC, TOOL_DOC])
    @patch("coco.call_llm", side_effect=[_llm_text("NO"), _llm_text("fallback")])
    def test_gate_sees_only_user_knowledge(self, call_llm, _retrieve, _learned) -> None:
        coco._ask(coco.AskRequest(query="くじら"))

        gate_prompt = call_llm.call_args_list[0].args[0][0]["content"]
        self.assertIn("船中八策", gate_prompt)
        self.assertNotIn("get_daz_scene_nodes", gate_prompt)

    @patch("coco.retrieve_knowledge", return_value=[USER_DOC])
    @patch("coco.call_llm", side_effect=[_llm_text("fallback")])
    def test_can_be_disabled(self, call_llm, _retrieve, _learned) -> None:
        with patch.object(coco, "KNOWLEDGE_FIRST_ENABLED", False):
            response = coco._ask(coco.AskRequest(query="くじら"))

        self.assertEqual(response, {"answer": "fallback"})
        self.assertEqual(call_llm.call_count, 1)


if __name__ == "__main__":
    unittest.main()
