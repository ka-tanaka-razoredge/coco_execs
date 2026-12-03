"""hello_mcp: ローカルの Hello World MCP サーバーを呼ぶツール (MCP 連携の動作確認用)。

- サーバー: ~/_source_codes/mcp/mcp_server/hello_world.py (Streamable HTTP, 認証なし)
  起動: cd ~/_source_codes/mcp && source .venv/bin/activate && python mcp_server/hello_world.py
- 接続先: 環境変数 MCP_SERVER_HELLO_WORLD_URL (既定 http://127.0.0.1:8765/mcp)
- Coco に公開するもの: tool の hello_world と、resource の一覧・読み取り。
  prompt はユーザーが選んで使うものなので LLM のツールにはしていない。
"""

import os
from pathlib import Path

import requests

from tools import mcp_client

DEFAULT_MCP_SERVER_HELLO_WORLD_URL = "http://127.0.0.1:8765/mcp"
REQUEST_TIMEOUT = 10
MAX_RESOURCE_TEXT_CHARS = 4000

HELLO_MCP_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"


def hello_mcp_url() -> str:
    return os.environ.get("MCP_SERVER_HELLO_WORLD_URL") or DEFAULT_MCP_SERVER_HELLO_WORLD_URL


def _error(message: str) -> dict:
    return {"tool_name": "hello_mcp", "error": message}


def _with_session(action):
    """セッションを張って action(session) を実行し、通信エラーを Coco のエラー形式に変える。"""
    url = hello_mcp_url()
    try:
        return action(mcp_client.McpSession(url, timeout=REQUEST_TIMEOUT))
    except requests.ConnectionError:
        return _error(
            f"Hello MCP サーバー ({url}) に接続できません。"
            "~/_source_codes/mcp/mcp_server/hello_world.py が起動しているか確認してください。"
        )
    except (mcp_client.McpError, mcp_client.McpAuthError, requests.RequestException) as error:
        return _error(f"Hello MCP の呼び出しに失敗しました: {error}")


# ---- tool -----------------------------------------------------------------


def hello_world() -> dict:
    def action(session):
        result = session.call_tool("hello_world", {})
        if result.get("isError"):
            return _error(mcp_client.result_text(result)[:300])
        return {"text": mcp_client.result_text(result)}

    return _with_session(action)


# ---- resource -------------------------------------------------------------


def list_resources() -> dict:
    def action(session):
        resources = [
            {k: r.get(k) for k in ("uri", "title", "description", "mimeType") if r.get(k)}
            for r in session.list_resources()
        ]
        templates = [
            {k: t.get(k) for k in ("uriTemplate", "title", "description", "mimeType") if t.get(k)}
            for t in session.list_resource_templates()
        ]
        return {"resources": resources, "resource_templates": templates}

    return _with_session(action)


def read_resource(uri: str) -> dict:
    uri = (uri or "").strip()
    if not uri:
        return _error("uri を指定してください。一覧は mcp_server_hello_world_list_resources で確認できます。")

    def action(session):
        result = session.read_resource(uri)
        contents = result.get("contents", [])
        text = mcp_client.resource_text(result)
        if not text and contents:
            return _error(f"{uri} はテキストではないため表示できません。")
        output = {"uri": uri, "mimeType": contents[0].get("mimeType") if contents else None, "text": text}
        if len(text) > MAX_RESOURCE_TEXT_CHARS:
            output["text"] = text[:MAX_RESOURCE_TEXT_CHARS]
            output["truncated"] = True
        return output

    return _with_session(action)


# ---- Coco への登録 ---------------------------------------------------------

HELLO_MCP_TOOL_LIST = [
    {
        "type": "function",
        "function": {
            "name": "mcp_server_hello_world",
            "description": (
                "Call the hello_world tool on the local Hello World MCP server and return its text. "
                "Use only when the user asks to test or call the Hello MCP server."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mcp_server_hello_world_list_resources",
            "description": (
                "List the resources of the local Hello World MCP server: fixed URIs and URI templates "
                "such as hello://greeting/{name}. Use before reading when the URI is unknown."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mcp_server_hello_world_read_resource",
            "description": (
                "Read one resource of the local Hello World MCP server by URI and return its text. "
                "For a template, fill in the parameter, e.g. hello://greeting/Coco."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "uri": {"type": "string", "description": "Resource URI, e.g. hello://message"},
                },
                "required": ["uri"],
            },
        },
    },
]

HELLO_MCP_TOOL_NAMES = {tool["function"]["name"] for tool in HELLO_MCP_TOOL_LIST}

HELLO_MCP_TOOL_HANDLERS = {
    "mcp_server_hello_world": lambda args: hello_world(),
    "mcp_server_hello_world_list_resources": lambda args: list_resources(),
    "mcp_server_hello_world_read_resource": lambda args: read_resource(args.get("uri", "")),
}
