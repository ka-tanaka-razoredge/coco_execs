import unittest
from unittest.mock import MagicMock, patch

import coco
from tools.shiki import agent as shiki


class ShikiTests(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch.object(shiki, "_wiki_it_client", None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_registered(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        self.assertEqual(names.count("shiki"), 1)
        self.assertIn("shiki", coco.TOOL_HANDLERS)
        self.assertIn("Shiki agent guidance", coco.rag_messages("q", [])[0]["content"])

    def test_system_prompt_is_built_from_configurations(self) -> None:
        prompt = shiki.ShikiAgent.system_prompt
        self.assertIn("あなたは Shiki", prompt)
        self.assertIn("<!-- rules/wiki_it.md -->", prompt)
        # knowledge/README.md はディレクトリの説明なので読み込まない
        self.assertNotIn("knowledge/README.md", prompt)

    def test_react_tools_are_wiki_it_only(self) -> None:
        names = {tool["function"]["name"] for tool in coco.SHIKI_REACT_TOOL_LIST}
        self.assertEqual(
            names,
            {"shiki", "get_wiki_it_page", "list_wiki_it_pages", "search_wiki_it"},
        )

    def test_actions_call_wiki_it(self) -> None:
        client = MagicMock()
        client.get_page.return_value = "page text"
        client.list_pages.return_value = [{"id": "start"}]
        client.search.return_value = [{"id": "infra:docker"}]
        with patch.object(shiki, "get_wiki_it", return_value=client):
            self.assertEqual(shiki.handle_wiki_it({"action": "get_page", "page": "start"}), "page text")
            self.assertEqual(shiki.handle_wiki_it({"action": "list_pages"}), [{"id": "start"}])
            self.assertEqual(
                shiki.handle_wiki_it({"action": "search", "keyword": "docker"}),
                [{"id": "infra:docker"}],
            )
        client.get_page.assert_called_once_with("start")
        client.search.assert_called_once_with("docker")

    def test_rejects_write_and_missing_arguments(self) -> None:
        for args in (
            {"action": "put_page", "page": "start", "text": "x"},
            {"action": "get_page"},
            {"action": "search"},
            {},
        ):
            with self.assertRaises(ValueError):
                shiki.handle_wiki_it(args)

    def test_requires_environment_configuration(self) -> None:
        with patch.dict(shiki.os.environ, {}, clear=True):
            with self.assertRaisesRegex(
                RuntimeError, "WIKI_IT_URL, WIKI_IT_USER, WIKI_IT_PASSWORD must be set"
            ):
                shiki.get_wiki_it()

    def test_shiki_call_runs_react_loop(self) -> None:
        search_call = {
            "id": "call-1",
            "function": {"name": "shiki", "arguments": '{"action": "search", "keyword": "docker"}'},
        }
        page_call = {
            "id": "call-2",
            "function": {"name": "get_wiki_it_page", "arguments": '{"page": "infra:docker"}'},
        }
        initial_message = {"role": "assistant", "tool_calls": [search_call]}
        follow_up = {"choices": [{"message": {"role": "assistant", "tool_calls": [page_call]}}]}
        final_response = {"choices": [{"message": {"role": "assistant", "content": "Shiki answer"}}]}

        with (
            patch("coco.execute_tool", side_effect=[[{"id": "infra:docker"}], "Docker page"]),
            patch("coco.call_llm", side_effect=[follow_up, final_response]) as call_llm,
        ):
            answer, results = coco.run_shiki_react(
                [{"role": "user", "content": "docker のページを shiki で見て"}],
                initial_message,
            )

        self.assertEqual(answer, "Shiki answer")
        self.assertEqual(results, [[{"id": "infra:docker"}], "Docker page"])
        self.assertEqual(call_llm.call_args_list[0].kwargs["tools"], coco.SHIKI_REACT_TOOL_LIST)


if __name__ == "__main__":
    unittest.main()
