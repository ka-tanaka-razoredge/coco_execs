"""canva_mcp: Canva MCP サーバー (https://api.canva.com/connect/v1/mcp) を使うツール。

REST 版 (tools/vendors/canva) とは別のトークンを使う。
- 環境変数: CANVA_CLIENT_ID / CANVA_CLIENT_SECRET (REST 版と共通), CANVA_MCP_SCOPES (任意)
- 初回はブラウザで http://127.0.0.1:8616/canva/mcp/oauth/start を開いて許可する。
  Redirect URL は REST 版と共通 (/canva/oauth/callback)。state でどちらの認可かを判別する。
- トークンは coco_execs/.canva_mcp_token.json に保存する。
- MCP は Streamable HTTP (JSON-RPC over HTTP POST)。呼び出しごとに initialize してからツールを呼ぶ。
"""

import base64
import hashlib
import itertools
import json
import os
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import requests

COCO_DIR = Path(__file__).resolve().parents[3]
TOKEN_PATH = COCO_DIR / ".canva_mcp_token.json"

MCP_URL = "https://api.canva.com/connect/v1/mcp"
AUTHORIZE_URL = "https://www.canva.com/api/oauth/authorize"
TOKEN_URL = "https://api.canva.com/auth/v1/oauth/token"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8616/canva/oauth/callback"
DEFAULT_SCOPES = (
    "profile:read design:meta:read design:content:read design:content:write asset:read asset:write"
)
START_URL = "http://127.0.0.1:8616/canva/mcp/oauth/start"
PROTOCOL_VERSION = "2025-06-18"

REQUEST_TIMEOUT = 60
STATE_TTL_SECONDS = 600

_pending_states: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()
_ids = itertools.count(1)


class CanvaMcpAuthError(RuntimeError):
    pass


class CanvaMcpError(RuntimeError):
    pass


def _redirect_uri() -> str:
    return os.environ.get("CANVA_REDIRECT_URI") or DEFAULT_REDIRECT_URI


def _client_credentials() -> tuple[str, str]:
    client_id = os.environ.get("CANVA_CLIENT_ID")
    client_secret = os.environ.get("CANVA_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise CanvaMcpAuthError("CANVA_CLIENT_ID, CANVA_CLIENT_SECRET must be set")
    return client_id, client_secret


# ---- OAuth ---------------------------------------------------------------


def build_authorize_url() -> str:
    client_id, _ = _client_credentials()
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    state = "mcp_" + secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        for key in [k for k, (_, t) in _pending_states.items() if now - t > STATE_TTL_SECONDS]:
            del _pending_states[key]
        _pending_states[state] = (verifier, now)
    query = {
        "code_challenge": challenge,
        "code_challenge_method": "s256",
        "scope": os.environ.get("CANVA_MCP_SCOPES") or DEFAULT_SCOPES,
        "response_type": "code",
        "client_id": client_id,
        "state": state,
        "redirect_uri": _redirect_uri(),
        "resource": MCP_URL,
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def owns_state(state: str | None) -> bool:
    return bool(state) and state.startswith("mcp_")


def _request_token(data: dict) -> dict:
    client_id, client_secret = _client_credentials()
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    response = requests.post(
        TOKEN_URL,
        data={**data, "resource": MCP_URL},
        headers={"Authorization": f"Basic {basic}"},
        timeout=REQUEST_TIMEOUT,
    )
    if response.status_code != 200:
        raise CanvaMcpAuthError(f"token request failed ({response.status_code}): {response.text[:300]}")
    token = response.json()
    token["expires_at"] = time.time() + int(token.get("expires_in", 0))
    TOKEN_PATH.write_text(json.dumps(token), encoding="utf-8")
    try:
        TOKEN_PATH.chmod(0o600)
    except OSError:
        pass
    return token


def exchange_code(code: str, state: str) -> None:
    with _lock:
        entry = _pending_states.pop(state, None)
    if entry is None or time.time() - entry[1] > STATE_TTL_SECONDS:
        raise CanvaMcpAuthError("state が無効か期限切れです。/canva/mcp/oauth/start からやり直してください。")
    _request_token(
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": entry[0],
            "redirect_uri": _redirect_uri(),
        }
    )


def get_access_token() -> str:
    with _lock:
        if not TOKEN_PATH.exists():
            raise CanvaMcpAuthError("not connected")
        token = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
        if time.time() < token.get("expires_at", 0) - 60:
            return token["access_token"]
        if not token.get("refresh_token"):
            raise CanvaMcpAuthError("token expired")
        return _request_token(
            {"grant_type": "refresh_token", "refresh_token": token["refresh_token"]}
        )["access_token"]


def is_connected() -> bool:
    return TOKEN_PATH.exists()


# ---- MCP client (Streamable HTTP) ----------------------------------------


def _parse_rpc_response(response: requests.Response) -> dict | None:
    content_type = response.headers.get("content-type") or ""
    if "text/event-stream" in content_type:
        message = None
        for line in response.text.splitlines():
            if line.startswith("data:"):
                data = json.loads(line[5:].strip())
                if "result" in data or "error" in data:
                    message = data
        return message
    if not response.text.strip():
        return None
    return response.json()


class McpSession:
    def __init__(self) -> None:
        self.headers = {
            "Authorization": f"Bearer {get_access_token()}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        result = self._rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "coco", "version": "1.0"},
            },
        )
        version = result.get("protocolVersion")
        if version:
            self.headers["MCP-Protocol-Version"] = version
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _post(self, body: dict) -> requests.Response:
        response = requests.post(MCP_URL, headers=self.headers, json=body, timeout=REQUEST_TIMEOUT)
        session_id = response.headers.get("mcp-session-id")
        if session_id:
            self.headers["Mcp-Session-Id"] = session_id
        if response.status_code == 401:
            raise CanvaMcpAuthError(f"unauthorized: {response.text[:200]}")
        if response.status_code >= 400:
            raise CanvaMcpError(f"MCP HTTP {response.status_code}: {response.text[:300]}")
        return response

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        body = {"jsonrpc": "2.0", "id": next(_ids), "method": method}
        if params is not None:
            body["params"] = params
        message = _parse_rpc_response(self._post(body))
        if message is None:
            raise CanvaMcpError(f"no response to {method}")
        if "error" in message:
            raise CanvaMcpError(f"{method} failed: {message['error']}")
        return message["result"]

    def list_tools(self) -> list[dict]:
        tools, cursor = [], None
        while True:
            result = self._rpc("tools/list", {"cursor": cursor} if cursor else {})
            tools.extend(result.get("tools", []))
            cursor = result.get("nextCursor")
            if not cursor:
                return tools

    def call_tool(self, name: str, arguments: dict) -> dict:
        return self._rpc("tools/call", {"name": name, "arguments": arguments})


def list_mcp_tools() -> list[dict]:
    return McpSession().list_tools()


def call_mcp_tool(name: str, arguments: dict) -> dict:
    return McpSession().call_tool(name, arguments)


# ---- Coco tools ----------------------------------------------------------
# 生成系だけを公開する。REST 版 (tools/vendors/canva) の検索・書き出し・アップロードと
# 重複させないため。REST 版は coco.py の CANVA_REST_ENABLED で無効化している。

CANVA_MCP_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
GENERATED_DIR = COCO_DIR / "generated"
MAX_CANVA_MCP_TOOL_STEPS = 2
IMAGE_POLL_SECONDS = 3
IMAGE_TIMEOUT_SECONDS = 120
DESIGN_TIMEOUT_SECONDS = 240


def _result_data(result: dict) -> dict:
    """tools/call の結果から JSON データを取り出す (structuredContent か最初の text)。"""
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    for content in result.get("content", []):
        if content.get("type") == "text":
            try:
                data = json.loads(content["text"])
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict):
                return data
    return {}


def _result_text(result: dict) -> str:
    texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
    return " ".join(texts)[:500]


def _error_result(message: str, hint: str) -> dict:
    return {"tool_name": "canva_mcp", "error": message, "hint": hint}


def _with_errors(func):
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except CanvaMcpAuthError as error:
            return _error_result(
                f"Canva MCP is not connected: {error}",
                f"Ask the user to open {START_URL} in a browser and allow access, then retry.",
            )
        except (CanvaMcpError, requests.RequestException) as error:
            return _error_result(str(error), "Tell the user the Canva request failed. Do not retry more than once.")

    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    return wrapper


@_with_errors
def generate_image(prompt: str) -> dict:
    session = McpSession()
    started = session.call_tool("generate-image", {"prompt": prompt, "user_intent": "Generate an image"})
    job_id = _result_data(started).get("jobId")
    if started.get("isError") or not job_id:
        return _error_result(f"generate-image failed: {_result_text(started)}", "Rephrase the prompt and retry once.")

    deadline = time.time() + IMAGE_TIMEOUT_SECONDS
    while True:
        time.sleep(IMAGE_POLL_SECONDS)
        polled = session.call_tool("get-generate-image-job", {"jobId": job_id, "user_intent": "Check image job"})
        data = _result_data(polled)
        status = data.get("status")
        if status == "FAILURE":
            return _error_result(
                f"image generation failed: {data.get('failureType')} {data.get('failureMessage')}",
                "Tell the user why it failed.",
            )
        if status == "SUCCESS":
            break
        if time.time() > deadline:
            return _error_result("image generation timed out", "Tell the user to try again later.")

    results = (data.get("result") or {}).get("results", [])
    media_id = next((r.get("id") for r in results if r.get("type") == "MEDIA"), None)
    app_output = ((polled.get("_meta") or {}).get("com.canva/mcpAppOutput") or {}).get("result") or {}
    # resource_link はプレビュー用の大きい PNG (期限付き URL)。手元に保存しておく
    preview_url = next(
        (c.get("uri") for c in polled.get("content", []) if c.get("type") == "resource_link"), None
    )
    output = {"media_id": media_id, "canva_url": app_output.get("canvaUrl")}
    if preview_url and media_id:
        GENERATED_DIR.mkdir(exist_ok=True)
        path = GENERATED_DIR / f"canva_{media_id}.png"
        download = requests.get(preview_url, timeout=REQUEST_TIMEOUT)
        download.raise_for_status()
        path.write_bytes(download.content)
        output["file"] = f"generated/{path.name}"
    return output


def _find_design(data):
    """完了したジョブ結果から design 情報 (design_id / edit_url など) を探す。"""
    if isinstance(data, dict):
        design_id = data.get("design_id") or data.get("id")
        if isinstance(design_id, str) and design_id.startswith("D") and (
            "edit_url" in data or "urls" in data or "design_id" in data
        ):
            urls = data.get("urls") or {}
            return {
                "design_id": design_id,
                "title": data.get("title"),
                "edit_url": data.get("edit_url") or urls.get("edit_url"),
                "view_url": data.get("view_url") or urls.get("view_url"),
            }
        values = data.values()
    elif isinstance(data, list):
        values = data
    else:
        return None
    for value in values:
        found = _find_design(value)
        if found:
            return found
    return None


@_with_errors
def generate_design(brief: str) -> dict:
    session = McpSession()
    started = session.call_tool("create-design", {"brief": brief, "user_intent": "Create a design"})
    data = _result_data(started)
    if started.get("isError") or not data.get("job_id"):
        return _error_result(f"create-design failed: {_result_text(started)}", "Rephrase the brief and retry once.")

    job_id = data["job_id"]
    deadline = time.time() + DESIGN_TIMEOUT_SECONDS
    while True:
        design = _find_design(data)
        if design:
            return {"design": design}
        policy = data.get("polling_policy") or {}
        token = data.get("continuation_token")
        if not token or time.time() > deadline:
            return _error_result(
                f"design generation did not finish: {json.dumps(data, ensure_ascii=False)[:300]}",
                "Tell the user to check Canva later.",
            )
        time.sleep(min(max(float(policy.get("wait_seconds") or 5), 1), 30))
        polled = session.call_tool(
            "get-create-design-async-job",
            {"job_id": job_id, "continuation_token": token, "user_intent": "Check design job"},
        )
        if polled.get("isError"):
            return _error_result(f"design job failed: {_result_text(polled)}", "Tell the user why it failed.")
        data = _result_data(polled)


CANVA_MCP_TOOL_LIST = [
    {
        "type": "function",
        "function": {
            "name": "canva_generate_image",
            "description": (
                "Generate an image with Canva AI from a text prompt and save it under generated/. "
                "Use only when the user asks for Canva; otherwise use generate_image (Stable Diffusion)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "The user's image request, copied as written."},
                },
                "required": ["prompt"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "canva_generate_design",
            "description": (
                "Generate a finished Canva design (poster, flyer, presentation, social post, doc, etc.) "
                "from a written brief with Canva AI and return its edit_url."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "brief": {"type": "string", "description": "What to create, in the user's own words."},
                },
                "required": ["brief"],
            },
        },
    },
]

CANVA_MCP_TOOL_NAMES = {tool["function"]["name"] for tool in CANVA_MCP_TOOL_LIST}

CANVA_MCP_TOOL_HANDLERS = {
    "canva_generate_image": lambda args: generate_image(args["prompt"]),
    "canva_generate_design": lambda args: generate_design(args["brief"]),
}
