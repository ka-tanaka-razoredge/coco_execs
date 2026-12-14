import json
import unittest
from unittest.mock import patch

import requests

import coco
from tools.sitri import agent as sitri


def call(name, args, call_id="call-1"):
    return {"id": call_id, "function": {"name": name, "arguments": json.dumps(args)}}


def message(content=None, tool_call=None):
    """Sitri の call_llm の応答 (メッセージそのもの)。"""
    result = {"role": "assistant", "content": content}
    if tool_call:
        result["tool_calls"] = [tool_call]
    return result


class SitriTests(unittest.TestCase):
    def test_coco_sees_only_the_sitri_agent(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        self.assertEqual(names.count("sitri"), 1)
        self.assertIn("sitri", coco.TOOL_HANDLERS)
        self.assertNotIn("query_pc", names)
        self.assertNotIn("query_pc", coco.TOOL_HANDLERS)
        self.assertEqual({"query_pc"}, sitri.SITRI_OWN_TOOL_NAMES)
        self.assertIn("sitri", coco.COCO_DIRECT_AGENTS)
        self.assertIn("sitri", coco.ANSWERING_AGENTS)

    def test_sitri_tool_takes_a_request_not_sql(self) -> None:
        parameters = sitri.SITRI_AGENT_TOOL["function"]["parameters"]
        self.assertEqual(parameters["required"], ["request"])

    def test_system_prompt_is_built_from_configurations(self) -> None:
        prompt = sitri.SitriAgent.system_prompt
        self.assertIn("あなたは Sitri", prompt)
        self.assertIn("query_pc", prompt)
        self.assertIn("<!-- rules/pc.md -->", prompt)
        self.assertNotIn("knowledge/README.md", prompt)

    def test_query_pc_calls_the_database(self) -> None:
        with patch.object(sitri, "call_pc", return_value=[{"id": 1}]) as call_pc:
            self.assertEqual(sitri.run_sitri_tool("query_pc", {"query": "SELECT 1"}), [{"id": 1}])
        call_pc.assert_called_once_with("SELECT 1")

    def test_write_sql_is_an_error_for_the_model(self) -> None:
        result = sitri.run_sitri_tool("query_pc", {"query": "DROP TABLE users"})
        self.assertEqual(result["error_type"], "ValueError")
        self.assertIn("Only read-only queries are allowed", result["error"])

    def test_missing_arguments_and_unknown_tools_are_errors_for_the_model(self) -> None:
        for name, args in (("query_pc", {}), ("run_shell", {"command": "ls"})):
            with self.subTest(name=name):
                self.assertIn("error", sitri.run_sitri_tool(name, args))

    def test_connection_failure_is_the_answer_without_asking_the_llm_again(self) -> None:
        replies = [message(tool_call=call("query_pc", {"query": "SELECT 1"}))]
        with (
            patch.object(sitri, "call_pc", side_effect=requests.ConnectionError("refused")),
            patch.object(sitri, "call_llm", side_effect=replies) as llm,
        ):
            result = sitri.run_sitri("PC を調べて")
        self.assertEqual(llm.call_count, 1)
        self.assertIn("接続できませんでした", result["answer"])
        self.assertEqual(result["tool_result"]["error_type"], "SitriUserMessage")

    def test_read_only_error_goes_back_to_the_llm_and_it_retries(self) -> None:
        replies = [
            message(tool_call=call("query_pc", {"query": "DELETE FROM tags"}, "c1")),
            message(tool_call=call("query_pc", {"query": "SELECT * FROM tags LIMIT 10"}, "c2")),
            message("Sitri answer"),
        ]
        with (
            patch("tools.sitri.tools.query_pc.requests.get") as get,
            patch.object(sitri, "call_llm", side_effect=replies) as llm,
        ):
            get.return_value.json.return_value = [{"name": "tag"}]
            result = sitri.run_sitri("tags を見て")

        self.assertEqual(result["answer"], "Sitri answer")
        self.assertIn("Only read-only queries are allowed", result["tool_results"][0]["error"])
        self.assertEqual(result["tool_results"][1], [{"name": "tag"}])
        get.assert_called_once()
        self.assertEqual(llm.call_args_list[0].kwargs["tools"], sitri.SITRI_OWN_TOOL_LIST)
        self.assertEqual(llm.call_args_list[0].args[0][0]["content"], sitri.SitriAgent.system_prompt)

    def test_last_step_has_no_tools(self) -> None:
        loop = [
            message(tool_call=call("query_pc", {"query": "SELECT 1"}, f"c{i}"))
            for i in range(sitri.MAX_SITRI_TOOL_STEPS - 1)
        ]
        with (
            patch.object(sitri, "call_pc", return_value=[]),
            patch.object(sitri, "call_llm", side_effect=[*loop, message("まとめ")]) as llm,
        ):
            result = sitri.run_sitri("一覧")
        self.assertEqual(result["answer"], "まとめ")
        self.assertIsNone(llm.call_args_list[-1].kwargs["tools"])

    def test_text_tool_call_is_recovered(self) -> None:
        text = json.dumps({"name": "query_pc", "parameters": {"query": "SELECT 1"}})
        recovered = sitri.recover_text_tool_call({"role": "assistant", "content": text})
        self.assertEqual(recovered["tool_calls"][0]["function"]["name"], "query_pc")

    def test_coco_hands_the_users_request_to_sitri_and_returns_its_answer(self) -> None:
        coco_reply = {"choices": [{"message": {"tool_calls": [call("sitri", {"request": "rewritten"})]}}]}
        with (
            patch("coco.retrieve_knowledge", return_value=[]),
            patch("coco.call_llm", side_effect=[coco_reply]) as coco_llm,
            patch.object(sitri, "call_llm", side_effect=[message("Sitri answer")]) as sitri_llm,
        ):
            result = coco.ask(coco.AskRequest(query="PC の一覧を sitri で見て"))

        self.assertEqual(result["answer"], "Sitri answer")
        self.assertEqual(result["tool"], "sitri")
        coco_llm.assert_called_once()
        self.assertEqual(sitri_llm.call_args.args[0][-1], {"role": "user", "content": "PC の一覧を sitri で見て"})

    def test_tools_command_runs_sitri_without_coco_llm(self) -> None:
        with (
            patch("coco.call_llm", side_effect=AssertionError("Coco must not call the LLM")),
            patch.object(sitri, "call_llm", side_effect=[message("ありました")]),
        ):
            result = coco.ask(coco.AskRequest(query="/tools sitri PC の一覧"))
        self.assertEqual(result["answer"], "ありました")
        self.assertEqual(result["skill"], "tools")


if __name__ == "__main__":
    unittest.main()
