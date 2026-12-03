"""fx_mcp: FX の stdio MCP サーバーを呼ぶツール。

- サーバー: ~/_source_codes/mcp/mcp_server/stdio_mcp_server_fx.py (stdio)
  Coco がツールを呼ぶたびに子プロセスとして起動し、結果を受け取ったら終了させる。事前の起動は不要。
- 起動コマンド: 環境変数 MCP_SERVER_FX_COMMAND (シェル風に分割する)。
  既定は mcp SDK の入った ~/_source_codes/mcp/.venv の python でサーバーを実行する。
- Coco に公開するもの: describe(rate, quantity=1, amount=0)
  → {"amount": (rate * quantity) / 25, "amount/DIVISOR": 同じ値, "quantity": amount / ((rate * quantity) / 25)}
"""

import os
import shlex
from pathlib import Path

from tools import mcp_client

MCP_PROJECT_DIR = Path.home() / "_source_codes" / "mcp"
DEFAULT_COMMAND = [
    str(MCP_PROJECT_DIR / ".venv" / "bin" / "python"),
    str(MCP_PROJECT_DIR / "mcp_server" / "stdio_mcp_server_fx.py"),
]
REQUEST_TIMEOUT = 15

FX_MCP_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"


def fx_mcp_command() -> list[str]:
    command = os.environ.get("MCP_SERVER_FX_COMMAND")
    return shlex.split(command) if command else list(DEFAULT_COMMAND)


def _error(message: str) -> dict:
    return {"tool_name": "fx_mcp", "error": message}


def describe(rate, quantity=None, amount=None) -> dict:
    if rate is None or rate == "":
        return _error("rate を指定してください。")
    arguments = {"rate": rate}
    # 省略された引数は送らず、サーバー側の既定値 (quantity=1, amount=0) に任せる
    for name, value in (("quantity", quantity), ("amount", amount)):
        if value is not None and value != "":
            arguments[name] = value

    command = fx_mcp_command()
    try:
        with mcp_client.McpStdioSession(command, timeout=REQUEST_TIMEOUT) as session:
            result = session.call_tool("describe", arguments)
            if result.get("isError"):
                return _error(mcp_client.result_text(result)[:300])
            return mcp_client.result_json(result)
    except mcp_client.McpError as error:
        return _error(f"FX MCP サーバーの呼び出しに失敗しました ({' '.join(command)}): {error}")


# ---- Coco への登録 ---------------------------------------------------------

FX_MCP_TOOL_LIST = [
    {
        "type": "function",
        "function": {
            "name": "mcp_server_fx_describe",
            "description": (
                "Call the describe tool on the FX MCP server. "
                "It returns {\"amount\": (rate * quantity) / 25, \"amount/DIVISOR\": same value, "
                "\"quantity\": input amount / ((rate * quantity) / 25)}. "
                "Use when the user asks for the FX amount or describe for a rate, quantity and amount."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "rate": {"type": "number", "description": "Rate, e.g. 158.65"},
                    "quantity": {"type": "number", "description": "Quantity, e.g. 150000. Defaults to 1 when omitted."},
                    "amount": {
                        "type": "number",
                        "description": "Amount given by the user, e.g. 190000. Defaults to 0 when omitted.",
                    },
                },
                "required": ["rate"],
            },
        },
    },
]

FX_MCP_TOOL_NAMES = {tool["function"]["name"] for tool in FX_MCP_TOOL_LIST}

FX_MCP_TOOL_HANDLERS = {
    "mcp_server_fx_describe": lambda args: describe(args.get("rate"), args.get("quantity"), args.get("amount")),
}
