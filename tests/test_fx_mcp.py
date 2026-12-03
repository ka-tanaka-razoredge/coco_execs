import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

import coco
from tools import mcp_client
from tools.fx_mcp import agent as fx

# mcp SDK を使わない偽の stdio MCP サーバー。argv[1] で振る舞いを変える。
FAKE_SERVER = textwrap.dedent(
    r'''
    import json, sys

    mode = sys.argv[1] if len(sys.argv) > 1 else "normal"

    def send(message):
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()

    if mode == "crash":
        sys.stderr.write("ModuleNotFoundError: No module named 'mcp'\n")
        sys.exit(1)

    for line in sys.stdin:
        message = json.loads(line)
        method, rid = message.get("method"), message.get("id")
        if mode == "silent" and method == "tools/call":
            continue
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-06-18", "capabilities": {}}})
        elif method == "tools/call":
            args = message["params"]["arguments"]
            # 応答の前に通知とサーバーからの ping を挟む (クライアントが読み飛ばす・応答することを確認)
            send({"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "hi"}})
            send({"jsonrpc": "2.0", "id": "srv-1", "method": "ping"})
            pong = json.loads(sys.stdin.readline())
            assert pong == {"jsonrpc": "2.0", "id": "srv-1", "result": {}}, pong
            if mode == "structured":
                result = {"content": [], "structuredContent": {"amount": 1.5}, "isError": False}
            elif "rate" not in args or not isinstance(args["rate"], (int, float)):
                result = {"content": [{"type": "text", "text": "Input should be a valid number"}], "isError": True}
            else:
                amount = args["rate"] * args.get("quantity", 1) / 25
                payload = {"amount": amount, "amount/DIVISOR": amount, "quantity": args.get("amount", 0) / amount}
                result = {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}
            send({"jsonrpc": "2.0", "id": rid, "result": result})
        elif rid is not None:
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "unknown"}})
    '''
)


class StdioTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.server = Path(cls._tmp.name) / "fake_server.py"
        cls.server.write_text(FAKE_SERVER, encoding="utf-8")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def command(self, mode: str = "normal") -> list[str]:
        return [sys.executable, str(self.server), mode]


class McpStdioSessionTests(StdioTestCase):
    def test_call_tool_skips_notifications_and_answers_ping(self) -> None:
        with mcp_client.McpStdioSession(self.command(), timeout=5) as session:
            result = session.call_tool("describe", {"rate": 150, "quantity": 2})
            process = session.process
        self.assertEqual(mcp_client.result_json(result)["amount"], 12.0)
        self.assertIsNotNone(process.poll(), "with を抜けたらプロセスは終了している")

    def test_result_json_prefers_structured_content(self) -> None:
        with mcp_client.McpStdioSession(self.command("structured"), timeout=5) as session:
            result = session.call_tool("describe", {"rate": 1})
        self.assertEqual(mcp_client.result_json(result), {"amount": 1.5})

    def test_rpc_error_raises(self) -> None:
        with mcp_client.McpStdioSession(self.command(), timeout=5) as session:
            with self.assertRaises(mcp_client.McpError):
                session.list_resources()

    def test_server_exit_reports_stderr(self) -> None:
        with self.assertRaises(mcp_client.McpError) as raised:
            mcp_client.McpStdioSession(self.command("crash"), timeout=5)
        self.assertIn("No module named 'mcp'", str(raised.exception))

    def test_timeout(self) -> None:
        with mcp_client.McpStdioSession(self.command("silent"), timeout=0.5) as session:
            with self.assertRaises(mcp_client.McpError) as raised:
                session.call_tool("describe", {"rate": 1})
        self.assertIn("tools/call", str(raised.exception))

    def test_missing_executable(self) -> None:
        with self.assertRaises(mcp_client.McpError) as raised:
            mcp_client.McpStdioSession(["/nonexistent/python", "server.py"])
        self.assertIn("起動できません", str(raised.exception))

    def test_result_json_rejects_non_json_text(self) -> None:
        with self.assertRaises(mcp_client.McpError):
            mcp_client.result_json({"content": [{"type": "text", "text": "not json"}]})


class FxMcpTests(StdioTestCase):
    def setUp(self) -> None:
        env = patch.dict(os.environ, {"MCP_SERVER_FX_COMMAND": f"{sys.executable} {self.server}"})
        env.start()
        self.addCleanup(env.stop)

    def test_describe_forwards_amount(self) -> None:
        result = coco.execute_tool("mcp_server_fx_describe", {"rate": 158.65, "quantity": 150000, "amount": 190000})
        self.assertAlmostEqual(result["amount"], 951900)
        self.assertAlmostEqual(result["amount/DIVISOR"], 951900)
        self.assertAlmostEqual(result["quantity"], 190000 / 951900)

    def test_describe_defaults_quantity_one_and_amount_zero(self) -> None:
        self.assertEqual(fx.describe(100), {"amount": 4.0, "amount/DIVISOR": 4.0, "quantity": 0.0})

    def test_amount_is_in_tool_schema(self) -> None:
        properties = fx.FX_MCP_TOOL_LIST[0]["function"]["parameters"]["properties"]
        self.assertEqual(set(properties), {"rate", "quantity", "amount"})

    def test_describe_requires_rate(self) -> None:
        self.assertIn("rate", fx.describe(None)["error"])

    def test_server_validation_error_is_returned(self) -> None:
        self.assertIn("valid number", fx.describe("abc")["error"])

    def test_launch_failure_is_returned_as_error(self) -> None:
        with patch.dict(os.environ, {"MCP_SERVER_FX_COMMAND": "/nonexistent/python server.py"}):
            result = fx.describe(1)
        self.assertIn("起動できません", result["error"])

    def test_default_command_uses_mcp_venv(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            command = fx.fx_mcp_command()
        self.assertTrue(command[0].endswith("_source_codes/mcp/.venv/bin/python"))
        self.assertTrue(command[1].endswith("mcp_server/stdio_mcp_server_fx.py"))

    def test_registered_in_coco(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        self.assertEqual(names.count("mcp_server_fx_describe"), 1)
        self.assertIn("mcp_server_fx_describe", coco.TOOL_HANDLERS)
        scored = coco.score_knowledge("FX の rate 150 で amount を計算して", coco.load_local_knowledge())
        self.assertIn("tools/fx_mcp/knowledge/fx_mcp.yaml", [d["_source"] for d in scored])


@unittest.skipUnless(all(Path(p).exists() for p in fx.DEFAULT_COMMAND), "実サーバー (~/_source_codes/mcp) がない")
class FxMcpRealServerTests(unittest.TestCase):
    """実際の stdio_mcp_server_fx.py (mcp SDK) を起動して確認する。"""

    def test_real_server(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MCP_SERVER_FX_COMMAND", None)
            result = fx.describe(158.65, 150000, 190000)
            self.assertAlmostEqual(result["amount"], 951900)
            self.assertAlmostEqual(result["quantity"], 190000 / 951900)
            self.assertEqual(fx.describe(50)["amount"], 2.0)
            self.assertIn("error", fx.describe("abc"))


if __name__ == "__main__":
    unittest.main()
