import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coco
from tools.daz import execute_daz_script


def response(status, body):
    return subprocess.CompletedProcess(
        args=[], returncode=0, stdout=json.dumps({"status": status, "body": json.dumps(body)}), stderr=""
    )


class DazToolTests(unittest.TestCase):
    def test_daz_knowledge_is_retrieved_from_its_new_location(self):
        documents = coco.score_knowledge("DAZ Studioのノード一覧", coco.load_local_knowledge())
        daz = next(doc for doc in documents if doc["_source"] == "tools/daz/knowledge/daz.yaml")
        self.assertIn(daz, coco.compact_knowledge_for_prompt(documents))
        self.assertIn("Scene.getNumNodes()", daz["content"]["scene"])

    def test_invalid_daz_knowledge_reports_the_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "knowledge").mkdir()
            daz_dir = root / "tools" / "daz" / "knowledge"
            daz_dir.mkdir(parents=True)
            (daz_dir / "broken.yaml").write_text("value: [", encoding="utf-8")
            with (
                patch.object(coco, "KNOWLEDGE_DIR", root / "knowledge"),
                patch.object(coco, "DAZ_KNOWLEDGE_DIR", daz_dir),
                self.assertRaisesRegex(ValueError, "broken.yaml"),
            ):
                coco.load_local_knowledge()

    @patch("tools.daz.agent.subprocess.run")
    def test_sends_script_as_json_and_returns_server_result(self, run):
        run.return_value = response(200, {"success": True, "result": "日本語"})
        script = '(function(){ return "日本語"; })()'

        self.assertEqual(execute_daz_script(script)["result"], "日本語")
        self.assertEqual(json.loads(run.call_args.kwargs["input"]), {"script": script})
        self.assertNotIn(script, run.call_args.args[0][-1])

    @patch("tools.daz.agent.subprocess.run")
    def test_reports_script_error_even_with_http_200(self, run):
        run.return_value = response(
            200, {"success": False, "error_code": "SCRIPT_ERROR", "error": "bad script"}
        )
        with self.assertRaisesRegex(RuntimeError, "SCRIPT_ERROR: bad script"):
            execute_daz_script("invalid")

    @patch("tools.daz.agent.subprocess.run")
    def test_reports_http_error(self, run):
        run.return_value = response(
            401, {"success": False, "error_code": "UNAUTHORIZED", "error": "invalid token"}
        )
        with self.assertRaisesRegex(RuntimeError, "UNAUTHORIZED: invalid token"):
            execute_daz_script("1")

    @patch("tools.daz.agent.subprocess.run")
    def test_timeout_warns_that_execution_may_continue(self, run):
        run.side_effect = subprocess.TimeoutExpired("powershell.exe", 130)
        with self.assertRaisesRegex(RuntimeError, "may still execute"):
            execute_daz_script("1")

    @patch("tools.daz.agent.subprocess.run")
    def test_reports_invalid_response_and_rejects_empty_script(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, stdout="not json", stderr="")
        with self.assertRaisesRegex(RuntimeError, "invalid response"):
            execute_daz_script("1")
        with self.assertRaisesRegex(ValueError, "non-empty"):
            execute_daz_script(" ")
        self.assertEqual(run.call_count, 1)

    def test_registered_tool_dispatches_through_coco(self):
        with patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": 2}) as execute:
            result = coco.execute_tool("execute_daz_script", {"script": "1 + 1"})
        self.assertEqual(result["result"], 2)
        execute.assert_called_once_with("1 + 1")
        self.assertEqual(
            sum(tool["function"]["name"] == "execute_daz_script" for tool in coco.LLM_TOOL_LIST),
            1,
        )

    def test_scene_info_dispatches_a_read_only_script(self):
        with patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": {"node_count": 2}}) as execute:
            result = coco.execute_tool("get_daz_scene_info", {})
        self.assertEqual(result["result"]["node_count"], 2)
        self.assertIn("Scene.getNumNodes()", execute.call_args.args[0])

    def test_scene_nodes_dispatches_a_read_only_script(self):
        with patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": ["Figure"]}) as execute:
            result = coco.execute_tool("get_daz_scene_nodes", {})
        self.assertEqual(result["result"], ["Figure"])
        self.assertIn("Scene.getNode(i).getLabel()", execute.call_args.args[0])

    def test_chat_uses_daz_tool_and_returns_its_result(self):
        tool_call = {
            "id": "call-1",
            "function": {
                "name": "execute_daz_script",
                "arguments": json.dumps({"script": "Scene.getNumNodes()"}),
            },
        }
        replies = [
            {"choices": [{"message": {"tool_calls": [tool_call]}}]},
            {"choices": [{"message": {"content": "2 nodes"}}]},
        ]
        with (
            patch("coco.retrieve_knowledge", return_value=[]),
            patch("coco.call_llm", side_effect=replies),
            patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": 2}),
        ):
            result = coco.ask(coco.AskRequest(query="DAZのノード数"))

        self.assertEqual(result["tool"], "execute_daz_script")
        self.assertEqual(result["tool_result"]["result"], 2)
        self.assertEqual(result["answer"], "2 nodes")


if __name__ == "__main__":
    unittest.main()
