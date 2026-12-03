import json
import unittest
from unittest.mock import MagicMock, patch

import requests

import coco
from tools import mcp_client
from tools.hello_mcp import agent as hello


def _response(status: int, body=None, content_type="application/json", headers=None, text=None) -> MagicMock:
    response = MagicMock()
    response.status_code = status
    response.headers = {"content-type": content_type, **(headers or {})}
    response.text = text if text is not None else ("" if body is None else json.dumps(body))
    response.json.return_value = body
    return response


def _sse(payload: dict) -> MagicMock:
    return _response(200, content_type="text/event-stream", text=f"event: message\ndata: {json.dumps(payload)}\n")


class McpClientTests(unittest.TestCase):
    def test_session_uses_given_url_without_auth(self) -> None:
        replies = [
            _sse({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}}),
            _response(202),
            _sse({"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "hello_world"}]}}),
        ]
        replies[0].headers["mcp-session-id"] = "s1"
        with patch.object(mcp_client.requests, "post", side_effect=replies) as post:
            tools = mcp_client.McpSession("http://example/mcp").list_tools()
        self.assertEqual([t["name"] for t in tools], ["hello_world"])
        last = post.call_args_list[-1]
        self.assertEqual(last.args[0], "http://example/mcp")
        self.assertNotIn("Authorization", last.kwargs["headers"])
        self.assertEqual(last.kwargs["headers"]["Mcp-Session-Id"], "s1")

    def _session_with(self, *results: dict):
        """initialize 済みのセッションと、続く RPC の応答を用意する。"""
        replies = [
            _sse({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}}),
            _response(202),
            *[_sse({"jsonrpc": "2.0", "id": 2, "result": r}) for r in results],
        ]
        post = patch.object(mcp_client.requests, "post", side_effect=replies)
        mock = post.start()
        self.addCleanup(post.stop)
        return mcp_client.McpSession("http://example/mcp"), mock

    def test_list_resources_follows_cursor(self) -> None:
        session, post = self._session_with(
            {"resources": [{"uri": "hello://a"}], "nextCursor": "c2"},
            {"resources": [{"uri": "hello://b"}]},
        )
        self.assertEqual([r["uri"] for r in session.list_resources()], ["hello://a", "hello://b"])
        self.assertEqual(post.call_args_list[2].kwargs["json"]["method"], "resources/list")
        self.assertEqual(post.call_args_list[3].kwargs["json"]["params"], {"cursor": "c2"})

    def test_list_resource_templates(self) -> None:
        session, post = self._session_with({"resourceTemplates": [{"uriTemplate": "hello://greeting/{name}"}]})
        self.assertEqual(session.list_resource_templates()[0]["uriTemplate"], "hello://greeting/{name}")
        self.assertEqual(post.call_args.kwargs["json"]["method"], "resources/templates/list")

    def test_read_resource(self) -> None:
        session, post = self._session_with(
            {"contents": [{"uri": "hello://greeting/Coco", "mimeType": "text/plain", "text": "Hello, Coco!"}]}
        )
        result = session.read_resource("hello://greeting/Coco")
        self.assertEqual(mcp_client.resource_text(result), "Hello, Coco!")
        self.assertEqual(post.call_args.kwargs["json"]["params"], {"uri": "hello://greeting/Coco"})

    def test_list_prompts(self) -> None:
        session, post = self._session_with({"prompts": [{"name": "greet", "arguments": [{"name": "name", "required": True}]}]})
        self.assertEqual(session.list_prompts()[0]["name"], "greet")
        self.assertEqual(post.call_args.kwargs["json"]["method"], "prompts/list")

    def test_get_prompt_stringifies_arguments_and_converts_messages(self) -> None:
        session, post = self._session_with(
            {
                "messages": [
                    {"role": "user", "content": {"type": "text", "text": "Q"}},
                    {"role": "assistant", "content": {"type": "text", "text": "A"}},
                    {"role": "user", "content": {"type": "image", "data": "...", "mimeType": "image/png"}},
                ]
            }
        )
        result = session.get_prompt("greet", {"name": "Coco", "count": 3})
        self.assertEqual(post.call_args.kwargs["json"]["params"], {"name": "greet", "arguments": {"name": "Coco", "count": "3"}})
        self.assertEqual(
            mcp_client.prompt_messages(result),
            [{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A"}],
        )

    def test_sse_is_decoded_as_utf8_and_split_only_on_sse_line_breaks(self) -> None:
        # \x85 は ISO-8859-1 で誤デコードした日本語に混じる文字。str.splitlines() はこれも改行扱いする
        payload = {"jsonrpc": "2.0", "id": 1, "result": {"text": "固定\x85の挨拶"}}
        response = _sse(payload)
        response.encoding = None
        self.assertEqual(mcp_client.parse_rpc_response(response), payload)
        self.assertEqual(response.encoding, "utf-8")

    def test_sse_joins_multiline_data_and_skips_notifications(self) -> None:
        text = (
            'event: message\r\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\r\n\r\n'
            'event: message\r\ndata: {"jsonrpc":"2.0","id":3,\r\ndata: "result":{"ok":true}}\r\n'
        )
        response = _response(200, content_type="text/event-stream", text=text)
        self.assertEqual(mcp_client.parse_rpc_response(response), {"jsonrpc": "2.0", "id": 3, "result": {"ok": True}})

    def test_rpc_error_raises(self) -> None:
        reply = _response(200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32600, "message": "bad"}})
        with patch.object(mcp_client.requests, "post", return_value=reply):
            with self.assertRaises(mcp_client.McpError):
                mcp_client.McpSession("http://example/mcp")


class HelloMcpTests(unittest.TestCase):
    def test_hello_world_returns_text(self) -> None:
        replies = [
            _sse({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}}),
            _response(202),
            _sse({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": "Hello, World!"}], "isError": False}}),
        ]
        with patch.dict(hello.os.environ, {}, clear=True), patch.object(mcp_client.requests, "post", side_effect=replies) as post:
            result = hello.hello_world()
        self.assertEqual(result, {"text": "Hello, World!"})
        self.assertEqual(post.call_args.args[0], hello.DEFAULT_MCP_SERVER_HELLO_WORLD_URL)
        self.assertEqual(post.call_args.kwargs["json"]["params"], {"name": "hello_world", "arguments": {}})

    def test_server_down_returns_error(self) -> None:
        with patch.object(mcp_client.requests, "post", side_effect=requests.ConnectionError("refused")):
            result = hello.hello_world()
        self.assertIn("hello_world.py", result["error"])

    def _replies(self, *results: dict) -> list:
        return [
            _sse({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}}),
            _response(202),
            *[_sse({"jsonrpc": "2.0", "id": 2, "result": r}) for r in results],
        ]

    def test_list_resources_returns_fixed_and_templates(self) -> None:
        replies = self._replies(
            {"resources": [{"uri": "hello://message", "name": "hello_message", "title": "Hello", "mimeType": "text/plain"}]},
            {"resourceTemplates": [{"uriTemplate": "hello://greeting/{name}", "name": "greeting"}]},
        )
        with patch.object(mcp_client.requests, "post", side_effect=replies):
            result = coco.execute_tool("mcp_server_hello_world_list_resources", {})
        self.assertEqual(result["resources"], [{"uri": "hello://message", "title": "Hello", "mimeType": "text/plain"}])
        self.assertEqual(result["resource_templates"], [{"uriTemplate": "hello://greeting/{name}"}])

    def test_read_resource_returns_text(self) -> None:
        replies = self._replies(
            {"contents": [{"uri": "hello://greeting/Coco", "mimeType": "text/plain", "text": "Hello, Coco!"}]}
        )
        with patch.object(mcp_client.requests, "post", side_effect=replies) as post:
            result = coco.execute_tool("mcp_server_hello_world_read_resource", {"uri": "hello://greeting/Coco"})
        self.assertEqual(result, {"uri": "hello://greeting/Coco", "mimeType": "text/plain", "text": "Hello, Coco!"})
        self.assertEqual(post.call_args.kwargs["json"]["params"], {"uri": "hello://greeting/Coco"})

    def test_read_resource_truncates_long_text(self) -> None:
        long_text = "x" * (hello.MAX_RESOURCE_TEXT_CHARS + 10)
        replies = self._replies({"contents": [{"uri": "hello://big", "text": long_text}]})
        with patch.object(mcp_client.requests, "post", side_effect=replies):
            result = hello.read_resource("hello://big")
        self.assertEqual(len(result["text"]), hello.MAX_RESOURCE_TEXT_CHARS)
        self.assertTrue(result["truncated"])

    def test_read_resource_rejects_binary_and_missing_uri(self) -> None:
        replies = self._replies({"contents": [{"uri": "hello://img", "mimeType": "image/png", "blob": "AAAA"}]})
        with patch.object(mcp_client.requests, "post", side_effect=replies):
            self.assertIn("テキストではない", hello.read_resource("hello://img")["error"])
        with patch.object(mcp_client.requests, "post") as post:
            self.assertIn("uri", hello.read_resource("  ")["error"])
        post.assert_not_called()

    def test_read_resource_unknown_uri_returns_error(self) -> None:
        replies = [
            *self._replies(),
            _sse({"jsonrpc": "2.0", "id": 2, "error": {"code": -32602, "message": "Unknown resource"}}),
        ]
        with patch.object(mcp_client.requests, "post", side_effect=replies):
            result = hello.read_resource("hello://nothing")
        self.assertIn("Unknown resource", result["error"])

    def test_registered_in_coco(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        for name in (
            "mcp_server_hello_world",
            "mcp_server_hello_world_list_resources",
            "mcp_server_hello_world_read_resource",
        ):
            self.assertEqual(names.count(name), 1)
            self.assertIn(name, coco.TOOL_HANDLERS)
        scored = coco.score_knowledge("MCP サーバーの hello world を呼んで", coco.load_local_knowledge())
        self.assertIn("tools/hello_mcp/knowledge/hello_mcp.yaml", [d["_source"] for d in scored])


if __name__ == "__main__":
    unittest.main()
