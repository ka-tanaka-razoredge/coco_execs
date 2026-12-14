import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from xmlrpc.client import DateTime, ProtocolError

import coco
from tools.shiki import agent as shiki
from tools.shiki.tools.wiki_it_helper import WikiItHelper

WIKI_IT_TOOLS = ("get_wiki_it_page", "list_wiki_it_pages", "search_wiki_it", "list_wiki_it_bookmarks")


def call(name, args, call_id="call-1"):
    return {"id": call_id, "function": {"name": name, "arguments": json.dumps(args)}}


def message(content=None, tool_call=None):
    """Shiki の call_llm の応答 (メッセージそのもの)。"""
    result = {"role": "assistant", "content": content}
    if tool_call:
        result["tool_calls"] = [tool_call]
    return result


class ShikiTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch.object(shiki, "_wiki_it_client", None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_coco_sees_only_the_shiki_agent(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        self.assertEqual(names.count("shiki"), 1)
        self.assertIn("shiki", coco.TOOL_HANDLERS)
        for name in WIKI_IT_TOOLS:
            self.assertNotIn(name, names)
            self.assertNotIn(name, coco.TOOL_HANDLERS)
        self.assertEqual(set(WIKI_IT_TOOLS), shiki.SHIKI_OWN_TOOL_NAMES)

    def test_shiki_prompt_is_not_in_coco_prompt(self) -> None:
        content = coco.rag_messages("q", [])[0]["content"]
        self.assertNotIn("Shiki agent guidance", content)
        self.assertNotIn("あなたは Shiki", content)

    def test_system_prompt_is_built_from_configurations(self) -> None:
        prompt = shiki.ShikiAgent.system_prompt
        self.assertIn("あなたは Shiki", prompt)
        self.assertIn("search_wiki_it", prompt)
        self.assertIn("<!-- rules/wiki_it.md -->", prompt)
        # knowledge/README.md はディレクトリの説明なので読み込まない
        self.assertNotIn("knowledge/README.md", prompt)

    def test_bookmarks_are_the_answer_without_asking_the_llm_again(self) -> None:
        reply = message(tool_call=call("list_wiki_it_bookmarks", {}))
        # 本物の bookmarks.md はブックマークを足すたびに変わるので、テスト用のファイルを読ませる
        bookmarks = Path(tempfile.mkdtemp()) / "bookmarks.md"
        bookmarks.write_text(
            "# ブックマーク\n\n説明の文。\n\n- `ai_agent.index`: AI agent の目次\n", encoding="utf-8"
        )
        with (
            patch.object(shiki, "_wiki_it_helper", WikiItHelper(bookmarks_file=bookmarks)),
            patch.object(shiki, "call_llm", side_effect=[reply]) as llm,
            patch.object(shiki, "get_wiki_it", side_effect=AssertionError("must not touch wiki_it")),
        ):
            result = shiki.run_shiki("list bookmarks")
        llm.assert_called_once()
        self.assertEqual(result["answer"], "ブックマーク:\n- `ai_agent.index`: AI agent の目次")
        self.assertEqual(result["tool_results"], [result["answer"]])

    def test_tools_call_wiki_it(self) -> None:
        client = MagicMock()
        client.get_page.return_value = "page text"
        client.list_pages.return_value = [{"id": "start"}]
        client.search.return_value = [{"id": "infra:docker"}]
        with patch.object(shiki, "get_wiki_it", return_value=client):
            self.assertEqual(shiki.run_shiki_tool("get_wiki_it_page", {"page": "start"}), "page text")
            self.assertEqual(shiki.run_shiki_tool("list_wiki_it_pages", {}), [{"id": "start"}])
            self.assertEqual(shiki.run_shiki_tool("search_wiki_it", {"keyword": "docker"}), [{"id": "infra:docker"}])
        client.get_page.assert_called_once_with("start")
        client.search.assert_called_once_with("docker")

    def test_missing_arguments_and_unknown_tools_are_errors_for_the_model(self) -> None:
        for name, args in (
            ("get_wiki_it_page", {}),
            ("search_wiki_it", {}),
            ("put_wiki_it_page", {"page": "start", "text": "x"}),
        ):
            with self.subTest(name=name):
                self.assertIn("error", shiki.run_shiki_tool(name, args))

    def test_requires_environment_configuration(self) -> None:
        with patch.dict(shiki.os.environ, {}, clear=True):
            with self.assertRaisesRegex(
                shiki.ShikiUserMessage, "WIKI_IT_URL, WIKI_IT_USER, WIKI_IT_PASSWORD を設定してください"
            ):
                shiki.get_wiki_it()

    def test_login_failure_is_the_answer_without_asking_the_llm_again(self) -> None:
        env = {"WIKI_IT_URL": "http://wiki/xmlrpc.php", "WIKI_IT_USER": "u", "WIKI_IT_PASSWORD": "p"}
        replies = [message(tool_call=call("get_wiki_it_page", {"page": "start"}))]
        with (
            patch.dict(shiki.os.environ, env),
            patch.object(shiki, "WikiIt", side_effect=Exception("DokuWiki login failed")),
            patch.object(shiki, "call_llm", side_effect=replies) as llm,
        ):
            result = shiki.run_shiki("start を見て")
        self.assertEqual(llm.call_count, 1)
        self.assertIn("ログインできませんでした", result["answer"])
        self.assertIn("WIKI_IT_PASSWORD", result["answer"])
        self.assertEqual(result["tool_result"]["error_type"], "ShikiUserMessage")

    def test_unauthorized_call_is_a_user_message(self) -> None:
        client = MagicMock()
        client.get_page.side_effect = ProtocolError("wiki/xmlrpc.php", 401, "Unauthorized", {})
        with patch.object(shiki, "get_wiki_it", return_value=client):
            result = shiki.run_shiki_tool("get_wiki_it_page", {"page": "start"})
        self.assertEqual(result["error_type"], "ShikiUserMessage")
        self.assertIn("HTTP 401", result["error"])

    def test_missing_page_argument_is_still_returned_to_the_llm(self) -> None:
        replies = [
            message(tool_call=call("get_wiki_it_page", {}, "c1")),
            message("ページ名が必要です"),
        ]
        with patch.object(shiki, "call_llm", side_effect=replies) as llm:
            result = shiki.run_shiki("見て")
        self.assertEqual(llm.call_count, 2)
        self.assertEqual(result["answer"], "ページ名が必要です")

    def test_repeats_wiki_tools_until_the_llm_returns_an_answer(self) -> None:
        replies = [
            message(tool_call=call("search_wiki_it", {"keyword": "docker"}, "c1")),
            message(tool_call=call("get_wiki_it_page", {"page": "infra:docker"}, "c2")),
            message("Shiki answer"),
        ]
        client = MagicMock()
        client.search.return_value = [{"id": "infra:docker"}]
        client.get_page.return_value = "Docker page"
        with (
            patch.object(shiki, "get_wiki_it", return_value=client),
            patch.object(shiki, "call_llm", side_effect=replies) as llm,
        ):
            result = shiki.run_shiki("docker のページを見て")

        self.assertEqual(result["answer"], "Shiki answer")
        self.assertEqual(result["tool_results"], [[{"id": "infra:docker"}], "Docker page"])
        self.assertEqual(llm.call_args_list[0].kwargs["tools"], shiki.SHIKI_OWN_TOOL_LIST)
        self.assertEqual(llm.call_args_list[0].args[0][0]["content"], shiki.ShikiAgent.system_prompt)

    def test_serializes_xmlrpc_datetime_and_truncates_large_results(self) -> None:
        large_page = "page-" + "x" * (shiki.TOOL_RESULT_CHAR_LIMIT + 500)
        replies = [
            message(tool_call=call("list_wiki_it_pages", {}, "c1")),
            message(tool_call=call("get_wiki_it_page", {"page": "start"}, "c2")),
            message("done"),
        ]
        client = MagicMock()
        client.list_pages.return_value = [{"updated": DateTime("20260908T120000")}]
        client.get_page.return_value = large_page
        with (
            patch.object(shiki, "get_wiki_it", return_value=client),
            patch.object(shiki, "call_llm", side_effect=replies) as llm,
        ):
            result = shiki.run_shiki("start を見て")

        self.assertEqual(result["answer"], "done")
        conversation = llm.call_args_list[2].args[0]
        self.assertIn("20260908T120000", conversation[-3]["content"])
        self.assertLessEqual(len(conversation[-1]["content"]), shiki.TOOL_RESULT_CHAR_LIMIT + 1)
        self.assertTrue(conversation[-1]["content"].endswith("…"))

    def test_last_step_has_no_tools(self) -> None:
        loop = [message(tool_call=call("list_wiki_it_pages", {}, f"c{i}")) for i in range(shiki.MAX_SHIKI_TOOL_STEPS - 1)]
        with (
            patch.object(shiki, "get_wiki_it", return_value=MagicMock(list_pages=lambda: [])),
            patch.object(shiki, "call_llm", side_effect=[*loop, message("まとめ")]) as llm,
        ):
            result = shiki.run_shiki("一覧")
        self.assertEqual(result["answer"], "まとめ")
        self.assertIsNone(llm.call_args_list[-1].kwargs["tools"])

    def test_text_tool_call_is_recovered(self) -> None:
        text = json.dumps({"name": "search_wiki_it", "parameters": {"keyword": "docker"}})
        recovered = shiki.recover_text_tool_call({"role": "assistant", "content": text})
        self.assertEqual(recovered["tool_calls"][0]["function"]["name"], "search_wiki_it")

    def test_coco_hands_the_users_request_to_shiki_and_returns_its_answer(self) -> None:
        coco_reply = {"choices": [{"message": {"tool_calls": [call("shiki", {"request": "rewritten"})]}}]}
        with (
            patch("coco.retrieve_knowledge", return_value=[]),
            patch("coco.call_llm", side_effect=[coco_reply]) as coco_llm,
            patch.object(shiki, "call_llm", side_effect=[message("Shiki answer")]) as shiki_llm,
        ):
            result = coco.ask(coco.AskRequest(query="docker のページを shiki で見て"))

        self.assertEqual(result["answer"], "Shiki answer")
        self.assertEqual(result["tool"], "shiki")
        coco_llm.assert_called_once()
        self.assertEqual(shiki_llm.call_args.args[0][-1], {"role": "user", "content": "docker のページを shiki で見て"})

    def test_tools_command_runs_shiki_without_coco_llm(self) -> None:
        with (
            patch("coco.call_llm", side_effect=AssertionError("Coco must not call the LLM")),
            patch.object(shiki, "call_llm", side_effect=[message("ありました")]),
        ):
            result = coco.ask(coco.AskRequest(query="/tools shiki docker のページ"))
        self.assertEqual(result["answer"], "ありました")
        self.assertEqual(result["skill"], "tools")


if __name__ == "__main__":
    unittest.main()
