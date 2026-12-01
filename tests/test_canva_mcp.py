import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import coco
from tools.vendors.canva_mcp import agent as mcp

ENV = {"CANVA_CLIENT_ID": "cid", "CANVA_CLIENT_SECRET": "secret"}


def _response(status: int, body=None, content_type="application/json", headers=None, text=None) -> MagicMock:
    response = MagicMock()
    response.status_code = status
    response.headers = {"content-type": content_type, **(headers or {})}
    response.text = text if text is not None else ("" if body is None else json.dumps(body))
    response.json.return_value = body
    return response


class CanvaMcpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for patcher in (
            patch.object(mcp, "TOKEN_PATH", Path(self.tmp.name) / "t.json"),
            patch.dict(mcp.os.environ, ENV, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _write_token(self) -> None:
        mcp.TOKEN_PATH.write_text(json.dumps({"access_token": "at", "refresh_token": "rt", "expires_at": time.time() + 3600}))

    def test_authorize_url_has_resource_and_mcp_state(self) -> None:
        query = parse_qs(urlparse(mcp.build_authorize_url()).query)
        self.assertEqual(query["resource"], [mcp.MCP_URL])
        self.assertEqual(query["redirect_uri"], ["http://127.0.0.1:8616/canva/oauth/callback"])
        self.assertTrue(mcp.owns_state(query["state"][0]))

    def test_shared_callback_dispatches_mcp_state(self) -> None:
        state = parse_qs(urlparse(mcp.build_authorize_url()).query)["state"][0]
        token = _response(200, {"access_token": "a", "refresh_token": "r", "expires_in": 3600})
        with patch.object(mcp.requests, "post", return_value=token) as post:
            response = coco.canva_oauth_callback(code="c", state=state)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(post.call_args.args[0], mcp.TOKEN_URL)
        self.assertEqual(post.call_args.kwargs["data"]["resource"], mcp.MCP_URL)
        self.assertTrue(mcp.is_connected())

    def test_callback_escapes_error(self) -> None:
        response = coco.canva_oauth_callback(error="<script>x</script>")
        self.assertNotIn(b"<script>", response.body)

    def test_session_initializes_then_calls_tool(self) -> None:
        self._write_token()
        replies = [
            _response(200, {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}}, headers={"mcp-session-id": "s1"}),
            _response(202),
            _response(200, content_type="text/event-stream",
                      text='event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"ok"}]}}\n'),
        ]
        with patch.object(mcp.requests, "post", side_effect=replies) as post:
            result = mcp.call_mcp_tool("search-designs", {"query": "x"})
        self.assertEqual(result["content"][0]["text"], "ok")
        last = post.call_args_list[-1].kwargs
        self.assertEqual(last["headers"]["Mcp-Session-Id"], "s1")
        self.assertEqual(last["headers"]["Authorization"], "Bearer at")
        self.assertEqual(last["json"]["params"], {"name": "search-designs", "arguments": {"query": "x"}})

    def test_not_connected(self) -> None:
        with self.assertRaises(mcp.CanvaMcpAuthError):
            mcp.list_mcp_tools()

    def test_tools_registered_and_knowledge(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        for name in mcp.CANVA_MCP_TOOL_NAMES:
            self.assertEqual(names.count(name), 1)
            self.assertIn(name, coco.TOOL_HANDLERS)
        scored = coco.score_knowledge("Canva AI でポスターを生成して", coco.load_local_knowledge())
        self.assertIn("tools/vendors/canva_mcp/knowledge/canva_mcp.yaml", [d["_source"] for d in scored])

    def test_generate_image_polls_and_saves_preview(self) -> None:
        session = MagicMock()
        session.call_tool.side_effect = [
            {"structuredContent": {"jobId": "job1"}},
            {"structuredContent": {"status": "PENDING"}},
            {
                "structuredContent": {"status": "SUCCESS", "result": {"results": [{"type": "MEDIA", "id": "MA1"}]}},
                "content": [{"type": "resource_link", "uri": "https://media.example/p.png"}],
                "_meta": {"com.canva/mcpAppOutput": {"result": {"canvaUrl": "https://www.canva.com/M/MA1"}}},
            },
        ]
        download = MagicMock(content=b"png")
        with (
            patch.object(mcp, "McpSession", return_value=session),
            patch.object(mcp, "GENERATED_DIR", Path(self.tmp.name)),
            patch.object(mcp, "IMAGE_POLL_SECONDS", 0),
            patch.object(mcp.requests, "get", return_value=download),
        ):
            result = mcp.generate_image("a red apple")
        self.assertEqual(result, {"media_id": "MA1", "canva_url": "https://www.canva.com/M/MA1", "file": "generated/canva_MA1.png"})
        self.assertEqual((Path(self.tmp.name) / "canva_MA1.png").read_bytes(), b"png")
        self.assertEqual(session.call_tool.call_args_list[0].args[1]["prompt"], "a red apple")

    def test_generate_image_failure(self) -> None:
        session = MagicMock()
        session.call_tool.side_effect = [
            {"structuredContent": {"jobId": "job1"}},
            {"structuredContent": {"status": "FAILURE", "failureType": "SAFETY", "failureMessage": "blocked"}},
        ]
        with patch.object(mcp, "McpSession", return_value=session), patch.object(mcp, "IMAGE_POLL_SECONDS", 0):
            result = mcp.generate_image("x")
        self.assertIn("SAFETY", result["error"])

    def test_generate_design_polls_with_continuation_token(self) -> None:
        session = MagicMock()
        session.call_tool.side_effect = [
            {"content": [{"type": "text", "text": json.dumps({"job_id": "j", "continuation_token": "c1", "polling_policy": {"wait_seconds": 0}})}]},
            {"content": [{"type": "text", "text": json.dumps({"status": "completed", "design": {"design_id": "DAB", "title": "t", "edit_url": "e"}})}]},
        ]
        with patch.object(mcp, "McpSession", return_value=session), patch.object(mcp.time, "sleep"):
            result = mcp.generate_design("poster for a bakery")
        self.assertEqual(result["design"]["design_id"], "DAB")
        poll_args = session.call_tool.call_args_list[1].args
        self.assertEqual(poll_args[0], "get-create-design-async-job")
        self.assertEqual(poll_args[1]["continuation_token"], "c1")

    def test_generate_not_connected_returns_hint(self) -> None:
        result = mcp.generate_image("x")
        self.assertIn("/canva/mcp/oauth/start", result["hint"])


if __name__ == "__main__":
    unittest.main()
