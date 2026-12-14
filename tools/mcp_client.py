"""汎用 MCP クライアント。

- McpSession: Streamable HTTP (JSON-RPC over HTTP POST)。接続先 URL と追加ヘッダー (認証など) を受け取る。
  canva_mcp (Bearer 認証付き) と hello_mcp (認証なしのローカルサーバー) で共用する。
- McpStdioSession: stdio。サーバーを子プロセスとして起動し、stdin/stdout で 1 行 1 メッセージの JSON-RPC を送る。
  fx_mcp で使う。

tools / resources / prompts の操作は _McpSessionBase に共通化し、送受信だけを各トランスポートで実装する。
"""

import itertools
import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
from collections import deque

import requests

logger = logging.getLogger(__name__)

DEFAULT_PROTOCOL_VERSION = "2025-06-18"
DEFAULT_TIMEOUT = 60

_ids = itertools.count(1)
_SSE_LINE_BREAK = re.compile(r"\r\n|\r|\n")


class McpAuthError(RuntimeError):
    """認証エラー (HTTP 401 など)。"""


class McpError(RuntimeError):
    """MCP サーバーとの通信・JSON-RPC のエラー。"""


def parse_rpc_response(response: requests.Response) -> dict | None:
    """JSON か SSE (text/event-stream) の応答から JSON-RPC メッセージを取り出す。"""
    content_type = response.headers.get("content-type") or ""
    if "text/event-stream" in content_type:
        # SSE は常に UTF-8。charset が付かないため requests は ISO-8859-1 と推測し、
        # 日本語が化けて \x85 などが混じる (splitlines() はそれも改行とみなす)。
        response.encoding = "utf-8"
        message = None
        data_lines: list[str] = []
        # SSE の改行は \r\n / \r / \n のみ。空行でイベントが終わる。末尾の "" は最後のイベントを確定させる
        for line in [*_SSE_LINE_BREAK.split(response.text), ""]:
            if line.startswith("data:"):
                data_lines.append(line[5:].removeprefix(" "))
            elif line == "" and data_lines:
                data = json.loads("\n".join(data_lines))
                data_lines = []
                if "result" in data or "error" in data:
                    message = data
        return message
    if not response.text.strip():
        return None
    return response.json()


class _McpSessionBase:
    """トランスポートに依存しない MCP の操作。サブクラスは _request と _notify を実装する。"""

    def _request(self, body: dict) -> dict | None:
        """id 付きのリクエストを送り、対応する応答メッセージを返す。"""
        raise NotImplementedError

    def _notify(self, body: dict) -> None:
        """応答のない通知を送る。"""
        raise NotImplementedError

    def _on_protocol_version(self, version: str) -> None:
        """initialize で決まったプロトコルバージョンを受け取る (HTTP はヘッダーに付ける)。"""

    def _initialize(self, protocol_version: str) -> None:
        result = self._rpc(
            "initialize",
            {
                "protocolVersion": protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "coco", "version": "1.0"},
            },
        )
        version = result.get("protocolVersion")
        if version:
            self._on_protocol_version(version)
        self._notify({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        body = {"jsonrpc": "2.0", "id": next(_ids), "method": method}
        if params is not None:
            body["params"] = params
        message = self._request(body)
        if message is None:
            raise McpError(f"no response to {method}")
        if "error" in message:
            raise McpError(f"{method} failed: {message['error']}")
        return message["result"]

    def _list_all(self, method: str, key: str) -> list[dict]:
        """nextCursor をたどって一覧を全件取得する。"""
        items, cursor = [], None
        while True:
            result = self._rpc(method, {"cursor": cursor} if cursor else {})
            items.extend(result.get(key, []))
            cursor = result.get("nextCursor")
            if not cursor:
                return items

    # ---- tools ----

    def list_tools(self) -> list[dict]:
        return self._list_all("tools/list", "tools")

    def call_tool(self, name: str, arguments: dict) -> dict:
        return self._rpc("tools/call", {"name": name, "arguments": arguments})

    # ---- resources ----

    def list_resources(self) -> list[dict]:
        """固定 URI のリソース一覧 (uri, name, title, mimeType など)。"""
        return self._list_all("resources/list", "resources")

    def list_resource_templates(self) -> list[dict]:
        """パラメータ付き URI のリソース一覧 (uriTemplate など)。"""
        return self._list_all("resources/templates/list", "resourceTemplates")

    def read_resource(self, uri: str) -> dict:
        """リソースを読む。結果は {"contents": [{"uri", "mimeType", "text" または "blob"}]}。"""
        return self._rpc("resources/read", {"uri": uri})

    # ---- prompts ----

    def list_prompts(self) -> list[dict]:
        """プロンプト一覧 (name, title, description, arguments)。"""
        return self._list_all("prompts/list", "prompts")

    def get_prompt(self, name: str, arguments: dict | None = None) -> dict:
        """引数を埋めたプロンプトを取得する。結果は {"description", "messages": [{"role", "content"}]}。

        MCP の仕様上、引数の値は文字列で渡す。
        """
        params = {"name": name}
        if arguments:
            params["arguments"] = {key: str(value) for key, value in arguments.items()}
        return self._rpc("prompts/get", params)


class McpSession(_McpSessionBase):
    """Streamable HTTP の MCP セッション (1 回分)。生成時に initialize まで済ませる。"""

    def __init__(
        self,
        url: str,
        headers: dict | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        protocol_version: str = DEFAULT_PROTOCOL_VERSION,
    ) -> None:
        self.url = url
        self.timeout = timeout
        self.headers = {
            **(headers or {}),
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        self._initialize(protocol_version)

    def _on_protocol_version(self, version: str) -> None:
        self.headers["MCP-Protocol-Version"] = version

    def _request(self, body: dict) -> dict | None:
        return parse_rpc_response(self._post(body))

    def _notify(self, body: dict) -> None:
        self._post(body)

    def _post(self, body: dict) -> requests.Response:
        response = requests.post(self.url, headers=self.headers, json=body, timeout=self.timeout)
        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self.headers["Mcp-Session-Id"] = session_id
        if response.status_code == 401:
            raise McpAuthError(f"unauthorized: {response.text[:200]}")
        if response.status_code >= 400:
            raise McpError(f"MCP HTTP {response.status_code}: {response.text[:300]}")
        return response


class McpStdioSession(_McpSessionBase):
    """stdio の MCP セッション。サーバーを子プロセスとして起動し、initialize まで済ませる。

    with 文で使い、抜けるときにプロセスを終了させる:
        with McpStdioSession([python, "server.py"]) as session:
            session.call_tool("describe", {"rate": 150})

    - stdout は 1 行 1 メッセージの JSON-RPC。応答の順序は送った順とは限らないため id で対応づける。
    - id のない通知 (ログなど) は読み飛ばす。サーバーからのリクエストは ping だけ応答し、他は未対応として返す。
    - stderr はログに流し、末尾数行をエラーメッセージに含める (起動直後の ImportError などがわかるように)。
    """

    STDERR_TAIL_LINES = 20

    def __init__(
        self,
        command: list[str],
        env: dict | None = None,
        cwd: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        protocol_version: str = DEFAULT_PROTOCOL_VERSION,
    ) -> None:
        self.command = list(command)
        self.timeout = timeout
        self._messages: queue.Queue = queue.Queue()
        self._stderr_tail: deque[str] = deque(maxlen=self.STDERR_TAIL_LINES)
        try:
            self.process = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=cwd,
                env={**os.environ, **(env or {})},
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except OSError as error:
            raise McpError(f"MCP サーバーを起動できません ({self.command[0]}): {error}") from error
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        try:
            self._initialize(protocol_version)
        except BaseException:
            self.close()
            raise

    # ---- 子プロセスの入出力 ----

    def _read_stdout(self) -> None:
        for line in self.process.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._messages.put(json.loads(line))
            except json.JSONDecodeError:
                logger.warning("MCP stdio: JSON でない出力を無視しました: %s", line[:200])
        self._messages.put(None)  # EOF (プロセス終了)

    def _read_stderr(self) -> None:
        for line in self.process.stderr:
            line = line.rstrip()
            self._stderr_tail.append(line)
            logger.debug("MCP stdio stderr: %s", line)

    def _write(self, body: dict) -> None:
        try:
            self.process.stdin.write(json.dumps(body, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as error:
            raise McpError(f"MCP サーバーに送信できません: {error}{self._stderr_hint()}") from error

    def _stderr_hint(self) -> str:
        return "\nstderr:\n" + "\n".join(self._stderr_tail) if self._stderr_tail else ""

    # ---- _McpSessionBase の実装 ----

    def _notify(self, body: dict) -> None:
        self._write(body)

    def _request(self, body: dict) -> dict | None:
        self._write(body)
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise McpError(f"{body['method']} の応答が {self.timeout} 秒以内にありませんでした")
            try:
                message = self._messages.get(timeout=remaining)
            except queue.Empty:
                continue
            if message is None:
                self.process.wait(timeout=1)  # stderr を読み切る猶予
                raise McpError(
                    f"MCP サーバーが終了しました (exit {self.process.returncode}){self._stderr_hint()}"
                )
            if "method" in message:
                self._handle_server_message(message)
            elif message.get("id") == body["id"]:
                return message

    def _handle_server_message(self, message: dict) -> None:
        if "id" not in message:
            return  # 通知 (notifications/message など)
        if message["method"] == "ping":
            self._write({"jsonrpc": "2.0", "id": message["id"], "result": {}})
        else:
            self._write(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "error": {"code": -32601, "message": f"method not supported: {message['method']}"},
                }
            )

    # ---- 終了処理 ----

    def close(self) -> None:
        """stdin を閉じてサーバーに終了を促し、終わらなければ terminate → kill する。"""
        if self.process.poll() is not None:
            return
        try:
            self.process.stdin.close()
        except OSError:
            pass
        for stop in (None, self.process.terminate, self.process.kill):
            if stop:
                stop()
            try:
                self.process.wait(timeout=2)
                return
            except subprocess.TimeoutExpired:
                continue

    def __enter__(self) -> "McpStdioSession":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


def result_json(result: dict):
    """tools/call の結果から JSON の値を取り出す。

    structuredContent があればそれを、なければ text コンテンツを JSON として読む。
    JSON でなければ McpError。
    """
    if "structuredContent" in result:
        return result["structuredContent"]
    text = result_text(result)
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise McpError(f"ツールの結果が JSON ではありません: {text[:200]}") from error


def result_text(result: dict) -> str:
    """tools/call の結果の text コンテンツを連結して返す。"""
    return " ".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")


def resource_text(result: dict) -> str:
    """resources/read の結果のテキストを連結して返す (blob は含めない)。"""
    return "\n".join(c["text"] for c in result.get("contents", []) if "text" in c)


def prompt_messages(result: dict) -> list[dict]:
    """prompts/get の結果を Coco の LLM 呼び出しに渡せる [{"role", "content": str}] に変換する。

    text 以外 (画像・埋め込みリソースなど) のコンテンツは今は捨てる。
    """
    messages = []
    for message in result.get("messages", []):
        content = message.get("content") or {}
        if content.get("type") == "text":
            messages.append({"role": message.get("role", "user"), "content": content.get("text", "")})
    return messages
