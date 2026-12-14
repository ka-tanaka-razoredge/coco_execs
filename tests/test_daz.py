import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coco
from tools.daz import agent, execute_daz_script


def response(status, body):
    return subprocess.CompletedProcess(
        args=[], returncode=0, stdout=json.dumps({"status": status, "body": json.dumps(body)}), stderr=""
    )


def call(name, args, call_id="call-1"):
    return {"id": call_id, "function": {"name": name, "arguments": json.dumps(args)}}


def llm_reply(content=None, tool_call=None):
    """Coco の call_llm の応答 (choices 付き)。"""
    message = {"content": content}
    if tool_call:
        message["tool_calls"] = [tool_call]
    return {"choices": [{"message": message}]}


def daz_message(content=None, tool_call=None):
    """DAZ agent の call_llm の応答 (メッセージそのもの)。"""
    message = {"role": "assistant", "content": content}
    if tool_call:
        message["tool_calls"] = [tool_call]
    return message


def coco_routes_to_daz(request="依頼"):
    """Coco のプロンプトで呼んだ LLM が daz を選ぶ応答。"""
    return [llm_reply(tool_call=call("daz", {"request": request}, "coco-1"))]


class DazToolTests(unittest.TestCase):
    def test_daz_knowledge_is_in_the_daz_agent_prompt_not_in_coco(self):
        prompt = agent.build_system_prompt()
        self.assertIn("Scene.getNumNodes()", prompt)
        self.assertIn("modify_daz_scene", prompt)
        sources = [doc["_source"] for doc in coco.load_local_knowledge()]
        self.assertFalse([source for source in sources if source.startswith("tools/daz/")])

    def test_invalid_daz_knowledge_reports_the_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            daz_dir = Path(temp_dir)
            (daz_dir / "broken.yaml").write_text("value: [", encoding="utf-8")
            with (
                patch.object(agent, "DAZ_KNOWLEDGE_DIR", daz_dir),
                self.assertRaisesRegex(ValueError, "broken.yaml"),
            ):
                agent.load_daz_knowledge()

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

    def test_coco_sees_only_the_daz_agent(self):
        coco_tools = {tool["function"]["name"] for tool in coco.LLM_TOOL_LIST}
        self.assertIn("daz", coco_tools)
        self.assertFalse(coco_tools & agent.DAZ_TOOL_NAMES)
        self.assertFalse(set(coco.TOOL_HANDLERS) & agent.DAZ_TOOL_NAMES)

    def test_read_only_script_dispatches_in_the_daz_agent(self):
        with patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": 2}) as execute:
            result = agent.run_daz_tool("execute_daz_script", {"script": "1 + 1"})
        self.assertEqual(result["result"], 2)
        execute.assert_called_once_with("1 + 1")

    def test_scene_info_dispatches_a_read_only_script(self):
        with patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": {"node_count": 2}}) as execute:
            result = agent.run_daz_tool("get_daz_scene_info", {})
        self.assertEqual(result["result"]["node_count"], 2)
        self.assertIn("Scene.getNumNodes()", execute.call_args.args[0])

    def test_scene_nodes_dispatches_a_read_only_script(self):
        with patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": ["Figure"]}) as execute:
            result = agent.run_daz_tool("get_daz_scene_nodes", {})
        self.assertEqual(result["result"], ["Figure"])
        self.assertIn("n.getLabel()", execute.call_args.args[0])
        self.assertIn("n.getName()", execute.call_args.args[0])

    def test_unknown_tool_is_an_error_for_the_model(self):
        result = agent.run_daz_tool("run_shell", {"command": "ls"})
        self.assertIn("Only DAZ tools", result["error"])

    def test_chat_hands_the_request_to_the_daz_agent_and_returns_its_answer(self):
        replies = [
            daz_message(tool_call=call("execute_daz_script", {"script": "Scene.getNumNodes()"})),
            daz_message("2 nodes"),
        ]
        with (
            patch("coco.retrieve_knowledge", return_value=[]),
            patch("coco.call_llm", side_effect=coco_routes_to_daz("書き換えられた依頼")) as coco_llm,
            patch("tools.daz.agent.call_llm", side_effect=replies) as daz_llm,
            patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": 2}),
        ):
            result = coco.ask(coco.AskRequest(query="DAZのノード数"))

        self.assertEqual(result["tool"], "execute_daz_script")
        self.assertEqual(result["tool_result"]["result"], 2)
        self.assertEqual(result["answer"], "2 nodes")
        coco_llm.assert_called_once()  # Coco does not rewrite the DAZ agent's answer
        # The user's own words go to the DAZ agent, not the Coco LLM's rewrite
        self.assertEqual(daz_llm.call_args_list[0].args[0][-1], {"role": "user", "content": "DAZのノード数"})

    def test_tools_command_runs_the_daz_agent_without_coco_llm(self):
        with (
            patch("coco.call_llm", side_effect=AssertionError("Coco must not call the LLM")),
            patch("tools.daz.agent.call_llm", side_effect=[daz_message("3 個です")]),
        ):
            result = coco.ask(coco.AskRequest(query="/tools daz シーンのノード数"))
        self.assertEqual(result["answer"], "3 個です")
        self.assertEqual(result["skill"], "tools")

    def test_llm_failure_is_the_answer(self):
        with (
            patch("coco.retrieve_knowledge", return_value=[]),
            patch("coco.call_llm", side_effect=coco_routes_to_daz()),
            patch("tools.daz.agent.call_llm", side_effect=RuntimeError("DAZ agent LLM request failed: boom")),
        ):
            result = coco.ask(coco.AskRequest(query="DAZのノード数"))
        self.assertIn("boom", result["answer"])


READ_SCRIPT = '(function(){ var n = Scene.findNodeByLabel("Genesis 9"); return n ? n.getLabel() : null; })()'
MODIFY_SCRIPT = (
    '(function(){ var n = Scene.findNodeByLabel("Genesis 9"); n.getXPosControl().setValue(10); '
    "return n.getXPosControl().getValue(); })()"
)


class ReadOnlyGuardTests(unittest.TestCase):
    def test_reads_are_allowed(self):
        self.assertEqual(agent.find_mutating_calls(READ_SCRIPT), [])
        self.assertEqual(
            agent.find_mutating_calls("(function(){ var n = Scene.getPrimarySelection(); return n && n.isSelected(); })()"),
            [],
        )

    def test_changes_are_detected(self):
        self.assertIn(".setValue(", agent.find_mutating_calls(MODIFY_SCRIPT))
        self.assertTrue(agent.find_mutating_calls("Scene.removeNode(n)"))
        self.assertTrue(agent.find_mutating_calls("n.select(true)"))
        self.assertTrue(agent.find_mutating_calls("App.getRenderMgr(); App.doSomething()"))

    def test_strings_and_comments_are_ignored(self):
        self.assertEqual(agent.find_mutating_calls('// n.setVisible(false)\nScene.findNodeByLabel(".setValue(")'), [])

    @patch("tools.daz.agent.subprocess.run")
    def test_read_only_tool_rejects_changes_without_running(self, run):
        result = agent.run_daz_tool("execute_daz_script", {"script": MODIFY_SCRIPT})
        self.assertIn("modify_daz_scene", result["error"])
        run.assert_not_called()


class FindContentTests(unittest.TestCase):
    def test_abbreviation_finds_the_base_figure_first(self):
        library = [
            {"root": "F:/Lib", "folder": "Poses G8F", "file": "P01 G8F.duf"},
            {"root": "F:/Lib", "folder": "Genesis 8 Female", "file": "Genesis 8.1 Basic Female.duf"},
            {"root": "F:/Lib", "folder": "Genesis 8 Female", "file": "Genesis 8 Basic Female.duf"},
            {"root": "F:/Lib", "folder": "Genesis 9", "file": "Genesis 9.duf"},
        ]
        with patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": library}):
            result = agent.run_daz_tool("find_daz_content", {"keyword": "G8F"})
        paths = [m["path"] for m in result["matches"]]
        self.assertEqual(paths[0], "F:/Lib/People/Genesis 8 Female/Genesis 8 Basic Female.duf")
        self.assertNotIn("F:/Lib/People/Genesis 9/Genesis 9.duf", paths)

    def test_no_match_says_so(self):
        with patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": []}):
            result = agent.run_daz_tool("find_daz_content", {"keyword": "G8F"})
        self.assertEqual(result["matches"], [])
        self.assertIn("No .duf file", result["note"])


class DazReactTests(unittest.TestCase):
    def setUp(self):
        agent.pending_daz_changes._items.clear()
        for target, kwargs in (
            ("coco.retrieve_knowledge", {"return_value": []}),
            # Coco のプロンプトで呼んだ LLM は毎回 daz を選ぶ
            ("coco.call_llm", {"side_effect": lambda *a, **k: coco_routes_to_daz()[0]}),
        ):
            patcher = patch(target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_script_error_is_fed_back_and_the_model_retries(self):
        replies = [
            daz_message(tool_call=call("execute_daz_script", {"script": "broken("}, "c1")),
            daz_message(tool_call=call("execute_daz_script", {"script": READ_SCRIPT}, "c2")),
            daz_message("Genesis 9 があります"),
        ]
        daz_results = [
            RuntimeError("DAZ Script Server SCRIPT_ERROR: SyntaxError line 1"),
            {"success": True, "result": "Genesis 9"},
        ]
        with (
            patch("tools.daz.agent.call_llm", side_effect=replies) as llm,
            patch("tools.daz.agent.execute_daz_script", side_effect=daz_results),
        ):
            result = coco.ask(coco.AskRequest(query="Genesis 9 はある?"))

        self.assertEqual(result["answer"], "Genesis 9 があります")
        self.assertIn("SCRIPT_ERROR", result["tool_results"][0]["error"])
        fed_back = next(m for m in llm.call_args_list[1].args[0] if m.get("tool_call_id") == "c1")
        self.assertEqual(fed_back["role"], "tool")
        self.assertIn("SCRIPT_ERROR", fed_back["content"])

    def test_modification_waits_for_confirmation_then_runs_once_with_undo(self):
        modify = call("modify_daz_scene", {"summary": "Genesis 9 を X=10 に移動", "script": MODIFY_SCRIPT}, "c1")
        with (
            patch("tools.daz.agent.call_llm", side_effect=[daz_message(tool_call=modify)]),
            patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": {"ok": True}}) as daz,
        ):
            proposed = coco.ask(coco.AskRequest(query="Genesis 9 を X=10 に移動して"))

        confirmation = proposed["confirmation"]
        self.assertEqual(confirmation["script"], MODIFY_SCRIPT)
        self.assertEqual(confirmation["running_message"], "DAZ Studio で実行中...")
        self.assertEqual(proposed["tool"], "modify_daz_scene")
        daz.assert_called_once()
        self.assertIn("new Function", daz.call_args.args[0])  # syntax check only, nothing applied
        self.assertNotIn("beginUndo", daz.call_args.args[0])

        with (
            patch("tools.daz.agent.call_llm", side_effect=[daz_message("X を 10 にしました")]) as llm,
            patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": 10}) as daz,
        ):
            applied = coco.confirm(coco.ConfirmRequest(id=confirmation["id"], approved=True))
            again = coco.confirm(coco.ConfirmRequest(id=confirmation["id"], approved=True))

        self.assertEqual(applied["answer"], "X を 10 にしました")
        daz.assert_called_once()
        self.assertIn("beginUndo()", daz.call_args.args[0])
        self.assertIn(json.dumps(MODIFY_SCRIPT), daz.call_args.args[0])
        self.assertIn('"result": 10', llm.call_args.args[0][-1]["content"])
        self.assertIn("処理済み", again["answer"])

    def test_cancel_does_not_run_the_change(self):
        modify = call("modify_daz_scene", {"summary": "削除", "script": "Scene.removeNode(n)"})
        with (
            patch("tools.daz.agent.call_llm", side_effect=[daz_message(tool_call=modify)]),
            patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": {"ok": True}}),
        ):
            proposed = coco.ask(coco.AskRequest(query="消して"))
        with patch("tools.daz.agent.execute_daz_script") as daz:
            result = coco.confirm(coco.ConfirmRequest(id=proposed["confirmation"]["id"], approved=False))
        daz.assert_not_called()
        self.assertIn("キャンセル", result["answer"])

    def test_syntax_error_is_returned_to_the_model_before_confirmation(self):
        replies = [
            daz_message(tool_call=call("modify_daz_scene", {"summary": "移動", "script": "n.setValue("}, "c1")),
            daz_message(tool_call=call("modify_daz_scene", {"summary": "移動", "script": MODIFY_SCRIPT}, "c2")),
        ]
        checks = [
            {"success": True, "result": {"ok": False, "error": "SyntaxError: Parse error"}},
            {"success": True, "result": {"ok": True}},
        ]
        with (
            patch("tools.daz.agent.call_llm", side_effect=replies) as llm,
            patch("tools.daz.agent.execute_daz_script", side_effect=checks),
        ):
            result = coco.ask(coco.AskRequest(query="移動して"))
        self.assertIn("Parse error", llm.call_args_list[1].args[0][-1]["content"])
        self.assertEqual(result["confirmation"]["script"], MODIFY_SCRIPT)

    def test_empty_final_answer_falls_back_to_the_actual_result(self):
        replies = [daz_message(tool_call=call("get_daz_scene_info", {})), daz_message("")]
        with (
            patch("tools.daz.agent.call_llm", side_effect=replies),
            patch("tools.daz.agent.execute_daz_script", return_value={"success": True, "result": {"node_count": 3}}),
        ):
            result = coco.ask(coco.AskRequest(query="ノード数"))
        self.assertIn('"node_count": 3', result["answer"])


if __name__ == "__main__":
    unittest.main()
