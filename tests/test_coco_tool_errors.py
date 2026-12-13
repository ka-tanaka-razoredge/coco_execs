import unittest
import json
import requests
from unittest.mock import patch
from xmlrpc.client import DateTime

import coco
from tools.miranda.agent import MirandaAgent
from tools.miranda.tools.yukari.tools.get_tweets import DEFAULT_TWEETS_URL, get_tweets
from tools.miranda.tools.yukari.tools.wiki_do import TOOL_SPEC as WIKI_DO_TOOL_SPEC
from tools.miranda.tools.andy.tools.query_razor_edge import (
    DEFAULT_ANDY_USERS_INDEX_URL,
    DEFAULT_GOLD_LOGIN_URL,
    DEFAULT_RAZOR_EDGE_QUERY_URL,
    TOOL_SPEC as QUERY_RAZOR_EDGE_TOOL_SPEC,
    query_razor_edge,
)


class MirandaPromptTests(unittest.TestCase):
    def test_razor_edge_guidance_answers_from_results_instead_of_echoing_them(self) -> None:
        prompt = MirandaAgent.system_prompt

        self.assertIn("Use andy for any question about the razoredge database", prompt)
        self.assertIn("do not return raw SQL, JSON, or database rows verbatim", prompt)
        self.assertIn("If the results are empty or insufficient, say so and do not guess", prompt)

    def test_razor_edge_tool_has_answer_guidance_and_is_hidden_from_coco(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]

        # Andy のツールなので Coco の LLM には見せない
        self.assertNotIn("query_razor_edge", names)
        self.assertIn(
            "Use the returned data to answer the user's question",
            QUERY_RAZOR_EDGE_TOOL_SPEC["function"]["description"],
        )

    def test_coco_sees_only_miranda_and_not_her_agents_or_their_tools(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        hidden = {
            "hideko", "andy", "yukari", "list_miranda_tools",
            "generate_discs", "query_razor_edge", "get_tweets", "wiki_do",
        }

        self.assertEqual(names.count("miranda"), 1)
        self.assertEqual(hidden & set(names), set())
        # Coco の prompt にも Miranda 配下のツール名を書かない (書くと llama31 が呼ぼうとして 500 になる)
        for name in ("andy", "yukari", "get_tweets", "wiki_do", "query_razor_edge"):
            self.assertNotIn(name, MirandaAgent.guidance)
        self.assertIn("miranda", MirandaAgent.guidance)


class MirandaTweetsTests(unittest.TestCase):
    def test_get_tweets_tool_is_registered_and_uses_default_pagination(self) -> None:
        login_response = unittest.mock.Mock()
        login_response.raise_for_status.return_value = None
        login_response.json.return_value = {"access_token": "test-token"}
        response = unittest.mock.Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"tweets": [{"id": 1}]}

        with (
            patch.dict(
                coco.os.environ,
                {"TWEETS_API_USERNAME": "test-user", "TWEETS_API_PASSWORD": "test-password"},
                clear=True,
            ),
            patch.object(
                get_tweets.__globals__["requests"],
                "post",
                return_value=login_response,
            ) as post,
            patch.object(
                get_tweets.__globals__["requests"],
                "get",
                return_value=response,
            ) as get,
        ):
            result = coco.execute_tool("get_tweets", {})

        self.assertIn("get_tweets", coco.TOOL_HANDLERS)
        self.assertEqual(result, {"tweets": [{"id": 1}]})
        post.assert_called_once_with(
            "https://razor-edge.net:3110/auth/login",
            json={"username": "test-user", "password": "test-password"},
            timeout=30,
        )
        get.assert_called_once_with(
            DEFAULT_TWEETS_URL,
            params={"page": 1, "limit": 100},
            headers={"Authorization": "Bearer test-token"},
            timeout=30,
        )

    def test_get_tweets_rejects_non_positive_pagination(self) -> None:
        with self.assertRaisesRegex(ValueError, "page must be a positive integer"):
            get_tweets(page=0)

    def test_get_tweets_accepts_numeric_string_pagination(self) -> None:
        login_response = unittest.mock.Mock()
        login_response.raise_for_status.return_value = None
        login_response.json.return_value = {"token": "test-token"}
        response = unittest.mock.Mock()
        response.raise_for_status.return_value = None
        response.json.return_value = []

        with (
            patch.dict(
                coco.os.environ,
                {"ANDY_USER": "test-user", "ANDY_PASSWORD": "test-password"},
                clear=True,
            ),
            patch.object(
                get_tweets.__globals__["requests"],
                "post",
                return_value=login_response,
            ),
            patch.object(
                get_tweets.__globals__["requests"],
                "get",
                return_value=response,
            ) as get,
        ):
            result = get_tweets(page="1", limit="100")

        self.assertEqual(result, [])
        get.assert_called_once_with(
            DEFAULT_TWEETS_URL,
            params={"page": 1, "limit": 100},
            headers={"Authorization": "Bearer test-token"},
            timeout=30,
        )

    def test_get_tweets_filters_by_keyword(self) -> None:
        login_response = unittest.mock.Mock()
        login_response.json.return_value = {"token": "t"}
        response = unittest.mock.Mock()
        response.json.return_value = {
            "tweets": [{"id": 1, "text": "コーラを飲んだ"}, {"id": 2, "text": "お茶"}]
        }

        with (
            patch.dict(coco.os.environ, {"ANDY_USER": "u", "ANDY_PASSWORD": "p"}, clear=True),
            patch.object(get_tweets.__globals__["requests"], "post", return_value=login_response),
            patch.object(get_tweets.__globals__["requests"], "get", return_value=response),
        ):
            result = coco.execute_tool("get_tweets", {"keyword": "コーラ"})

        self.assertEqual(result, {"tweets": [{"id": 1, "text": "コーラを飲んだ"}]})

    def test_get_tweets_requires_credentials_before_requesting_login(self) -> None:
        with (
            patch.dict(coco.os.environ, {}, clear=True),
            patch.object(get_tweets.__globals__["requests"], "post") as post,
        ):
            with self.assertRaisesRegex(RuntimeError, "TWEETS_API_USERNAME"):
                get_tweets()

        post.assert_not_called()

    def test_ask_returns_miranda_answer_without_another_coco_llm_call(self) -> None:
        miranda_call = {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "function": {
                                    "name": "miranda",
                                    "arguments": '{"request": "このツイートについて教えて"}',
                                },
                            }
                        ],
                    }
                }
            ]
        }
        miranda_result = {"answer": "Tweet answer", "tool_results": [{"answer": "Tweet answer"}]}

        with (
            patch("coco.retrieve_knowledge", return_value=[]),
            patch("coco.load_learned_knowledge", return_value=[]),
            patch("coco.execute_tool", return_value=miranda_result) as execute_tool,
            patch("coco.call_llm", return_value=miranda_call) as call_llm,
        ):
            result = coco.ask(coco.AskRequest(query="このツイートについて教えて"))

        self.assertEqual(result["tool"], "miranda")
        self.assertEqual(result["answer"], "Tweet answer")
        self.assertEqual(result["tool_result"], miranda_result)
        execute_tool.assert_called_once_with("miranda", {"request": "このツイートについて教えて"})
        call_llm.assert_called_once()


class ToolExecutionTests(unittest.TestCase):
    def test_execute_tool_returns_error_payload_for_tool_failure(self) -> None:
        def failing_handler(args):
            raise ValueError("Only read-only queries are allowed (SELECT / WITH).")

        with patch.dict(coco.TOOL_HANDLERS, {"query_pc": lambda args: failing_handler(args)}):
            result = coco.execute_tool("query_pc", {"query": "DROP TABLE users"})

        self.assertEqual(result["tool_name"], "query_pc")
        self.assertEqual(result["error"], "Only read-only queries are allowed (SELECT / WITH).")
        self.assertEqual(result["error_type"], "ValueError")


class WikiToolReactTests(unittest.TestCase):
    def test_query_razor_edge_falls_back_when_users_index_is_unauthorized(self) -> None:
        token_response = unittest.mock.Mock()
        token_response.status_code = 401
        token_response.json.return_value = {}
        token_response.cookies = {}
        token_response.text = ""

        query_response = unittest.mock.Mock()
        query_response.status_code = 200
        query_response.raise_for_status.return_value = None
        query_response.json.return_value = {"rows": [{"id": 1}]}

        with (
            patch.dict(
                coco.os.environ,
                {
                    "RAZOR_EDGE_QUERY_USER": "andy",
                    "RAZOR_EDGE_QUERY_PASSWORD": "secret",
                    "ANDY_API_KEY": "k1",
                },
                clear=True,
            ),
            patch.object(
                query_razor_edge.__globals__["requests"],
                "get",
                side_effect=[token_response, query_response],
            ) as get,
        ):
            result = query_razor_edge("SELECT * FROM tags LIMIT 1")

        self.assertEqual(result, {"rows": [{"id": 1}]})
        self.assertEqual(get.call_count, 2)
        get.assert_any_call(
            DEFAULT_RAZOR_EDGE_QUERY_URL,
            params={"query": "SELECT * FROM tags LIMIT 1"},
            headers={"x-api-key": "k1"},
            auth=("andy", "secret"),
            timeout=30,
        )

    def test_query_razor_edge_fetches_token_per_request_from_users_index(self) -> None:
        token_response = unittest.mock.Mock()
        token_response.status_code = 200
        token_response.raise_for_status.return_value = None
        token_response.json.return_value = {"token": "runtime-token"}
        token_response.cookies = {}
        token_response.text = ""

        query_response = unittest.mock.Mock()
        query_response.status_code = 200
        query_response.raise_for_status.return_value = None
        query_response.json.return_value = {"rows": [{"id": 1}]}

        with (
            patch.dict(
                coco.os.environ,
                {
                    "RAZOR_EDGE_QUERY_USER": "andy",
                    "RAZOR_EDGE_QUERY_PASSWORD": "secret",
                    "ANDY_API_KEY": "k1",
                },
                clear=True,
            ),
            patch.object(
                query_razor_edge.__globals__["requests"],
                "get",
                side_effect=[token_response, query_response],
            ) as get,
        ):
            result = query_razor_edge("SELECT * FROM tags LIMIT 1")

        self.assertEqual(result, {"rows": [{"id": 1}]})
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args_list[0].args[0], DEFAULT_ANDY_USERS_INDEX_URL)
        self.assertEqual(get.call_args_list[0].kwargs["auth"], ("andy", "secret"))
        self.assertEqual(get.call_args_list[0].kwargs["headers"], {"x-api-key": "k1"})
        self.assertEqual(get.call_args_list[1].args[0], DEFAULT_RAZOR_EDGE_QUERY_URL)
        self.assertEqual(
            get.call_args_list[1].kwargs["headers"],
            {"x-api-key": "k1", "Authorization": "Bearer runtime-token"},
        )

    def test_query_razor_edge_uses_andy_token_as_bearer(self) -> None:
        response = unittest.mock.Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = {"rows": [{"id": 1}]}

        with (
            patch.dict(coco.os.environ, {"ANDY_TOKEN": "abc123"}, clear=True),
            patch.object(query_razor_edge.__globals__["requests"], "get", return_value=response) as get,
        ):
            result = query_razor_edge("SELECT * FROM tags LIMIT 1")

        self.assertEqual(result, {"rows": [{"id": 1}]})
        get.assert_called_once_with(
            DEFAULT_RAZOR_EDGE_QUERY_URL,
            params={"query": "SELECT * FROM tags LIMIT 1"},
            headers={"Authorization": "Bearer abc123"},
            auth=None,
            timeout=30,
        )

    def test_query_razor_edge_token_mode_includes_api_key_header(self) -> None:
        response = unittest.mock.Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = {"rows": []}

        with (
            patch.dict(coco.os.environ, {"ANDY_TOKEN": "abc123", "ANDY_API_KEY": "k1"}, clear=True),
            patch.object(query_razor_edge.__globals__["requests"], "get", return_value=response) as get,
        ):
            query_razor_edge("SELECT 1")

        get.assert_called_once_with(
            DEFAULT_RAZOR_EDGE_QUERY_URL,
            params={"query": "SELECT 1"},
            headers={"x-api-key": "k1", "Authorization": "Bearer abc123"},
            auth=None,
            timeout=30,
        )

    def test_query_razor_edge_uses_query_param_and_andy_basic_auth(self) -> None:
        token_response = unittest.mock.Mock()
        token_response.status_code = 200
        token_response.raise_for_status.return_value = None
        token_response.json.return_value = {}
        token_response.cookies = {}
        token_response.text = ""

        query_response = unittest.mock.Mock()
        query_response.status_code = 200
        query_response.raise_for_status.return_value = None
        query_response.json.return_value = {"rows": [{"id": 1}]}

        with (
            patch.dict(
                coco.os.environ,
                {
                    "RAZOR_EDGE_QUERY_USER": "andy",
                    "RAZOR_EDGE_QUERY_PASSWORD": "secret",
                    "ANDY_API_KEY": "k1",
                },
                clear=True,
            ),
            patch.object(
                query_razor_edge.__globals__["requests"],
                "get",
                side_effect=[token_response, query_response],
            ) as get,
        ):
            result = query_razor_edge("SELECT * FROM tags LIMIT 1")

        self.assertEqual(result, {"rows": [{"id": 1}]})
        self.assertEqual(get.call_count, 2)
        get.assert_any_call(
            DEFAULT_RAZOR_EDGE_QUERY_URL,
            params={"query": "SELECT * FROM tags LIMIT 1"},
            headers={"x-api-key": "k1"},
            auth=("andy", "secret"),
            timeout=30,
        )

    def test_query_razor_edge_falls_back_to_bearer_header(self) -> None:
        response = unittest.mock.Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = {"rows": []}

        with (
            patch.dict(coco.os.environ, {"MONGODB_ACCESSOR_AUTHORIZATION": "Bearer test"}, clear=True),
            patch.object(query_razor_edge.__globals__["requests"], "get", return_value=response) as get,
        ):
            query_razor_edge("SELECT 1")

        get.assert_called_once_with(
            DEFAULT_RAZOR_EDGE_QUERY_URL,
            params={"query": "SELECT 1"},
            headers={"Authorization": "Bearer test"},
            auth=None,
            timeout=30,
        )

    def test_query_razor_edge_raises_clear_error_on_unauthorized(self) -> None:
        response = unittest.mock.Mock()
        response.status_code = 401
        response.raise_for_status.return_value = None

        with (
            patch.dict(coco.os.environ, {}, clear=True),
            patch.object(query_razor_edge.__globals__["requests"], "get", return_value=response),
        ):
            with self.assertRaisesRegex(
                Exception,
                "Tried dual-auth and token/basic/legacy auth \(with and without API key\)",
            ):
                query_razor_edge("SELECT 1")

    def test_query_razor_edge_retries_without_api_key_after_unauthorized(self) -> None:
        unauthorized_response = unittest.mock.Mock()
        unauthorized_response.status_code = 401
        unauthorized_response.raise_for_status.return_value = None

        ok_response = unittest.mock.Mock()
        ok_response.status_code = 200
        ok_response.raise_for_status.return_value = None
        ok_response.json.return_value = {"rows": [{"id": 1}]}

        with (
            patch.dict(coco.os.environ, {"ANDY_TOKEN": "abc123", "ANDY_API_KEY": "k1"}, clear=True),
            patch.object(
                query_razor_edge.__globals__["requests"],
                "get",
                side_effect=[unauthorized_response, ok_response],
            ) as get,
        ):
            result = query_razor_edge("SELECT 1")

        self.assertEqual(result, {"rows": [{"id": 1}]})
        self.assertEqual(get.call_count, 2)
        self.assertEqual(
            get.call_args_list[0].kwargs["headers"],
            {"x-api-key": "k1", "Authorization": "Bearer abc123"},
        )

    def test_query_razor_edge_uses_login_page_before_posting_credentials(self) -> None:
        login_page_response = unittest.mock.Mock()
        login_page_response.status_code = 200
        login_page_response.text = (
            '<form>'
            '<input type="hidden" name="_Token[fields]" value="csrf-123" />'
            '<input type="hidden" name="_Token[unlocked]" value="" />'
            '</form>'
        )

        login_response = unittest.mock.Mock()
        login_response.status_code = 200
        login_response.raise_for_status.return_value = None

        query_response = unittest.mock.Mock()
        query_response.status_code = 200
        query_response.raise_for_status.return_value = None
        query_response.json.return_value = {"rows": [{"id": 1}]}

        session = unittest.mock.Mock()
        session.headers = unittest.mock.Mock()
        session.headers.update.return_value = None
        session.get.side_effect = [login_page_response, query_response]
        session.post.return_value = login_response

        with (
            patch.dict(
                coco.os.environ,
                {
                    "BASIC_AUTHORIZATION_USER": "apache-user",
                    "BASIC_AUTHORIZATION_PASSWORD": "apache-pass",
                    "ANDY_USER": "andy",
                    "ANDY_PASSWORD": "secret",
                    "ANDY_API_KEY": "k1",
                },
                clear=True,
            ),
            patch.object(query_razor_edge.__globals__["requests"], "Session", return_value=session) as session_ctor,
        ):
            result = query_razor_edge("SELECT * FROM tags LIMIT 1")

        self.assertEqual(result, {"rows": [{"id": 1}]})
        session_ctor.assert_called_once_with()
        session.get.assert_any_call(
            DEFAULT_GOLD_LOGIN_URL,
            timeout=30,
            allow_redirects=True,
        )
        session.post.assert_called_once()
        self.assertEqual(session.post.call_args.kwargs["data"]["data[User][username]"], "andy")
        self.assertEqual(session.post.call_args.kwargs["data"]["data[User][password]"], "secret")
        self.assertEqual(session.post.call_args.kwargs["headers"], {"Referer": DEFAULT_GOLD_LOGIN_URL})
        self.assertEqual(
            session.post.call_args.kwargs["data"]["_Token[fields]"],
            "csrf-123",
        )
        self.assertEqual(
            session.get.call_args_list[1].kwargs,
            {
                "params": {"query": "SELECT * FROM tags LIMIT 1"},
                "timeout": 30,
            },
        )

    def test_query_razor_edge_prefers_session_flow_400_over_legacy_401(self) -> None:
        login_page_response = unittest.mock.Mock()
        login_page_response.status_code = 200
        login_page_response.text = ""

        query_400_response = unittest.mock.Mock()
        query_400_response.status_code = 400
        query_400_response.text = "bad query"
        query_400_response.raise_for_status.side_effect = requests.HTTPError(
            "400 Client Error",
            response=query_400_response,
        )

        legacy_401_response = unittest.mock.Mock()
        legacy_401_response.status_code = 401
        legacy_401_response.raise_for_status.return_value = None

        session = unittest.mock.Mock()
        session.headers = unittest.mock.Mock()
        session.headers.update.return_value = None
        session.get.side_effect = [login_page_response, query_400_response]
        session.post.return_value = unittest.mock.Mock(status_code=200)

        with (
            patch.dict(
                coco.os.environ,
                {
                    "BASIC_AUTHORIZATION_USER": "apache-user",
                    "BASIC_AUTHORIZATION_PASSWORD": "apache-pass",
                    "ANDY_USER": "andy",
                    "ANDY_PASSWORD": "secret",
                    "MONGODB_ACCESSOR_AUTHORIZATION": "Bearer legacy",
                },
                clear=True,
            ),
            patch.object(query_razor_edge.__globals__["requests"], "Session", return_value=session),
            patch.object(query_razor_edge.__globals__["requests"], "get", return_value=legacy_401_response) as get,
        ):
            with self.assertRaisesRegex(requests.HTTPError, "apache_basic_plus_cakephp_session returned status 400"):
                query_razor_edge("SELECT DISTINCT(resource) FROM sailing_ship")

        # 400 は認証の問題ではないので、ほかの認証方式は試さない
        get.assert_not_called()

    def test_query_razor_edge_rejects_non_read_only_sql(self) -> None:
        with self.assertRaisesRegex(ValueError, "Only read-only queries are allowed"):
            query_razor_edge("DELETE FROM tags")

    @patch("coco.load_local_knowledge", return_value=[{"title": "Local", "content": "example"}])
    @patch.dict(coco.os.environ, {}, clear=True)
    def test_retrieve_knowledge_falls_back_to_local_knowledge_without_auth(
        self, load_local_knowledge
    ) -> None:
        knowledge = coco.retrieve_knowledge("example")

        self.assertEqual(
            knowledge,
            [{"title": "Local", "content": "example"}],
        )
        load_local_knowledge.assert_called_once_with()

    def test_rag_messages_marks_wiki_tools_as_dokuwiki_not_markdown(self) -> None:
        messages = coco.rag_messages("wiki の内容を更新して", [])

        self.assertIn("DokuWiki markup", messages[0]["content"])
        self.assertIn("not standard Markdown", messages[0]["content"])

    def test_rag_messages_compacts_large_knowledge_payloads(self) -> None:
        huge_text = "x" * (coco.RAG_PROMPT_VALUE_LIMIT + 200)
        # Keep the size check independent of how long .coco/COCO.md grows.
        with patch.object(coco, "load_coco_instructions", return_value=""):
            messages = coco.rag_messages("example", [{"title": "doc", "content": huge_text}])

        self.assertLessEqual(len(messages[0]["content"]), coco.RAG_PROMPT_CHAR_LIMIT + 2000)
        self.assertIn("…", messages[0]["content"])

    def test_compact_knowledge_keeps_dictionary_keys_after_eighth_entry(self) -> None:
        content = {
            "root": {
                **{f"item-{index}": index for index in range(coco.RAG_PROMPT_LIST_LIMIT)},
                "blacklist": {
                    "日本酒": ["南部美人", "雨後の月"],
                },
            },
        }

        compacted = coco.compact_knowledge_for_prompt([content])

        self.assertEqual(
            compacted[0]["root"]["blacklist"]["日本酒"],
            ["南部美人", "雨後の月"],
        )

    def test_wiki_do_tool_description_mentions_dokuwiki_not_markdown(self) -> None:
        wiki_do = WIKI_DO_TOOL_SPEC

        self.assertIn("DokuWiki", wiki_do["function"]["description"])
        self.assertIn("not standard Markdown", wiki_do["function"]["description"])

    def test_repeats_wiki_tools_until_the_llm_returns_an_answer(self) -> None:
        search_call = {
            "id": "call-1",
            "function": {
                "name": "search_wiki_it",
                "arguments": '{"keyword": "docker"}',
            },
        }
        page_call = {
            "id": "call-2",
            "function": {
                "name": "get_wiki_it_page",
                "arguments": '{"page": "infra:docker"}',
            },
        }
        initial_message = {"role": "assistant", "tool_calls": [search_call]}
        follow_up = {
            "choices": [{"message": {"role": "assistant", "tool_calls": [page_call]}}]
        }
        final_response = {
            "choices": [{"message": {"role": "assistant", "content": "Final wiki answer"}}]
        }

        with (
            patch("coco.execute_tool", side_effect=[[{"id": "infra:docker"}], "Docker page"]) as execute_tool,
            patch("coco.call_llm", side_effect=[follow_up, final_response]) as call_llm,
        ):
            answer, results = coco.run_shiki_react(
                [{"role": "user", "content": "docker のページを見つけて"}],
                initial_message,
            )

        self.assertEqual(answer, "Final wiki answer")
        self.assertEqual(results, [[{"id": "infra:docker"}], "Docker page"])
        self.assertEqual(execute_tool.call_count, 2)
        self.assertEqual(call_llm.call_args_list[0].kwargs["tools"], coco.SHIKI_REACT_TOOL_LIST)
        self.assertEqual(call_llm.call_args_list[1].kwargs["tools"], coco.SHIKI_REACT_TOOL_LIST)

    def test_wiki_tool_react_serializes_xmlrpc_datetime_results(self) -> None:
        tool_call = {
            "id": "call-1",
            "function": {
                "name": "get_wiki_it_page",
                "arguments": '{"page": "start"}',
            },
        }
        initial_message = {"role": "assistant", "tool_calls": [tool_call]}
        final_response = {
            "choices": [{"message": {"role": "assistant", "content": "done"}}]
        }

        with (
            patch("coco.execute_tool", return_value={"updated": DateTime("20260908T120000")}) as execute_tool,
            patch("coco.call_llm", return_value=final_response) as call_llm,
        ):
            answer, results = coco.run_shiki_react(
                [{"role": "user", "content": "start を見て"}],
                initial_message,
            )

        self.assertEqual(answer, "done")
        self.assertEqual(results, [{"updated": DateTime("20260908T120000")}])
        execute_tool.assert_called_once()
        self.assertEqual(call_llm.call_args_list[0].kwargs["tools"], coco.SHIKI_REACT_TOOL_LIST)

    def test_wiki_tool_react_compacts_large_tool_results_before_llm_roundtrip(self) -> None:
        large_page = "page-" + ("x" * (coco.TOOL_PROMPT_VALUE_LIMIT + 500))
        tool_call = {
            "id": "call-1",
            "function": {
                "name": "get_wiki_it_page",
                "arguments": '{"page": "start"}',
            },
        }
        initial_message = {"role": "assistant", "tool_calls": [tool_call]}
        final_response = {
            "choices": [{"message": {"role": "assistant", "content": "done"}}]
        }

        with (
            patch("coco.execute_tool", return_value=large_page),
            patch("coco.call_llm", return_value=final_response) as call_llm,
        ):
            answer, results = coco.run_shiki_react(
                [{"role": "user", "content": "start を見て"}],
                initial_message,
            )

        self.assertEqual(answer, "done")
        self.assertEqual(results, [large_page])
        tool_message = call_llm.call_args_list[0].args[0][-1]
        self.assertLessEqual(len(tool_message["content"]), coco.TOOL_PROMPT_CHAR_LIMIT + 500)
        self.assertIn("…", tool_message["content"])

    def test_call_llm_retries_with_compacted_context_on_context_size_error(self) -> None:
        error_response = unittest.mock.Mock()
        error_response.status_code = 500
        error_response.text = (
            '{"error":{"message":"request (25029 tokens) exceeds the available context size (16384 tokens), try increasing it"}}'
        )
        error_response.json.return_value = {
            "error": {
                "message": (
                    "request (25029 tokens) exceeds the available context size (16384 tokens), try increasing it"
                )
            }
        }

        success_response = unittest.mock.Mock()
        success_response.status_code = 200
        success_response.text = '{"choices":[{"message":{"content":"ok"}}]}'
        success_response.json.return_value = {
            "choices": [{"message": {"content": "ok"}}]
        }

        messages = [
            {"role": "system", "content": "s" * 5000},
            {"role": "user", "content": "u" * 5000},
        ]
        tools = [WIKI_DO_TOOL_SPEC]

        with patch("coco.requests.post", side_effect=[error_response, success_response]) as post:
            result = coco.call_llm(messages, tools=tools)

        self.assertEqual(result["choices"][0]["message"]["content"], "ok")
        self.assertEqual(post.call_count, 2)

        retry_payload = post.call_args_list[1].kwargs["json"]
        self.assertLess(len(retry_payload["messages"][0]["content"]), len(messages[0]["content"]))
        self.assertLess(len(retry_payload["messages"][1]["content"]), len(messages[1]["content"]))
        self.assertNotIn("description", retry_payload["tools"][0]["function"])
        self.assertLess(len(json.dumps(retry_payload, ensure_ascii=False)), len(json.dumps({"model": coco.MODEL, "messages": messages, "tools": tools}, ensure_ascii=False)))


if __name__ == "__main__":
    unittest.main()
