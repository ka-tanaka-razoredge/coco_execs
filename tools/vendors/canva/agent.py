"""canva: Canva Connect API を使うツール。

認証は OAuth 2.0 (Authorization Code + PKCE)。
- 環境変数: CANVA_CLIENT_ID / CANVA_CLIENT_SECRET (必須), CANVA_REDIRECT_URI, CANVA_SCOPES (任意)
- 初回はブラウザで http://127.0.0.1:8616/canva/oauth/start を開いて許可する。
- トークンは coco_execs/.canva_token.json に保存し、期限切れ時は refresh token で更新する。
"""

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import requests

CANVA_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
COCO_DIR = Path(__file__).resolve().parents[3]
TOKEN_PATH = COCO_DIR / ".canva_token.json"
GENERATED_DIR = COCO_DIR / "generated"
# アップロードできるのは Coco が扱うこの 2 つのディレクトリ内のファイルだけ
UPLOAD_ALLOWED_DIRS = (COCO_DIR / "generated", COCO_DIR / "uploads")

AUTHORIZE_URL = "https://www.canva.com/api/oauth/authorize"
API_BASE = "https://api.canva.com/rest/v1"
TOKEN_URL = f"{API_BASE}/oauth/token"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8616/canva/oauth/callback"
DEFAULT_SCOPES = (
    "design:meta:read design:content:read design:content:write asset:read asset:write"
)
START_URL = "http://127.0.0.1:8616/canva/oauth/start"

MAX_CANVA_TOOL_STEPS = 3
LIST_LIMIT = 20
JOB_TIMEOUT_SECONDS = 60
JOB_POLL_SECONDS = 2
STATE_TTL_SECONDS = 600
REQUEST_TIMEOUT = 30
DESIGN_TYPES = ("doc", "presentation", "whiteboard")
EXPORT_FORMATS = ("png", "jpg", "pdf")

_pending_states: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


class CanvaAuthError(RuntimeError):
    pass


def _redirect_uri() -> str:
    return os.environ.get("CANVA_REDIRECT_URI") or DEFAULT_REDIRECT_URI


def _client_credentials() -> tuple[str, str]:
    client_id = os.environ.get("CANVA_CLIENT_ID")
    client_secret = os.environ.get("CANVA_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise CanvaAuthError("CANVA_CLIENT_ID, CANVA_CLIENT_SECRET must be set")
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
    state = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        for key in [k for k, (_, t) in _pending_states.items() if now - t > STATE_TTL_SECONDS]:
            del _pending_states[key]
        _pending_states[state] = (verifier, now)
    query = {
        "code_challenge": challenge,
        "code_challenge_method": "s256",
        "scope": os.environ.get("CANVA_SCOPES") or DEFAULT_SCOPES,
        "response_type": "code",
        "client_id": client_id,
        "state": state,
        "redirect_uri": _redirect_uri(),
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def _request_token(data: dict) -> dict:
    client_id, client_secret = _client_credentials()
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    response = requests.post(
        TOKEN_URL,
        data=data,
        headers={"Authorization": f"Basic {basic}"},
        timeout=REQUEST_TIMEOUT,
    )
    if response.status_code != 200:
        raise CanvaAuthError(f"token request failed ({response.status_code}): {response.text[:300]}")
    token = response.json()
    token["expires_at"] = time.time() + int(token.get("expires_in", 0))
    _save_token(token)
    return token


def exchange_code(code: str, state: str) -> None:
    with _lock:
        entry = _pending_states.pop(state, None)
    if entry is None or time.time() - entry[1] > STATE_TTL_SECONDS:
        raise CanvaAuthError("state が無効か期限切れです。/canva/oauth/start からやり直してください。")
    _request_token(
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": entry[0],
            "redirect_uri": _redirect_uri(),
        }
    )


def _save_token(token: dict) -> None:
    TOKEN_PATH.write_text(json.dumps(token), encoding="utf-8")
    try:
        TOKEN_PATH.chmod(0o600)
    except OSError:
        pass


def _load_token() -> dict | None:
    if not TOKEN_PATH.exists():
        return None
    return json.loads(TOKEN_PATH.read_text(encoding="utf-8"))


def get_access_token() -> str:
    with _lock:
        token = _load_token()
        if token is None:
            raise CanvaAuthError("not connected")
        if time.time() < token.get("expires_at", 0) - 60:
            return token["access_token"]
        if not token.get("refresh_token"):
            raise CanvaAuthError("token expired")
        # refresh token は 1 回限り。新しいトークンで上書き保存される
        return _request_token(
            {"grant_type": "refresh_token", "refresh_token": token["refresh_token"]}
        )["access_token"]


def is_connected() -> bool:
    return TOKEN_PATH.exists()


# ---- API -----------------------------------------------------------------


def _auth_error_result(error: Exception) -> dict:
    return {
        "tool_name": "canva",
        "error": f"Canva is not connected: {error}",
        "hint": f"Ask the user to open {START_URL} in a browser and allow access, then retry.",
    }


def _api(method: str, path: str, **kwargs) -> requests.Response:
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {get_access_token()}"
    return requests.request(
        method, f"{API_BASE}{path}", headers=headers, timeout=REQUEST_TIMEOUT, **kwargs
    )


def _api_error(response: requests.Response, hint: str) -> dict:
    return {
        "tool_name": "canva",
        "error": f"Canva API error {response.status_code}: {response.text[:300]}",
        "hint": hint,
    }


def _wait_job(path: str) -> dict:
    deadline = time.time() + JOB_TIMEOUT_SECONDS
    while True:
        response = _api("GET", path)
        response.raise_for_status()
        job = response.json()["job"]
        if job.get("status") != "in_progress" or time.time() > deadline:
            return job
        time.sleep(JOB_POLL_SECONDS)


def _design_summary(design: dict) -> dict:
    urls = design.get("urls") or {}
    return {
        "id": design.get("id"),
        "title": design.get("title"),
        "edit_url": urls.get("edit_url"),
        "view_url": urls.get("view_url"),
        "updated_at": design.get("updated_at"),
    }


def _with_auth(func):
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except CanvaAuthError as error:
            return _auth_error_result(error)
        except requests.RequestException as error:
            return {"tool_name": "canva", "error": str(error), "hint": "Retry once; if it fails again, tell the user."}

    wrapper.__name__ = func.__name__
    wrapper.__doc__ = func.__doc__
    return wrapper


@_with_auth
def list_designs(query: str | None = None) -> dict:
    params = {"query": query} if query else {}
    response = _api("GET", "/designs", params=params)
    if response.status_code != 200:
        return _api_error(response, "Retry without the query argument.")
    items = response.json().get("items", [])
    designs = [_design_summary(item) for item in items[:LIST_LIMIT]]
    return {"designs": designs, "count": len(designs), "truncated": len(items) > LIST_LIMIT}


@_with_auth
def create_design(title: str, design_type: str = "presentation") -> dict:
    if design_type not in DESIGN_TYPES:
        return {
            "tool_name": "canva",
            "error": f"invalid design_type: {design_type}",
            "hint": f"design_type must be one of {', '.join(DESIGN_TYPES)}.",
        }
    body = {"design_type": {"type": "preset", "name": design_type}, "title": title[:255]}
    response = _api("POST", "/designs", json=body)
    if response.status_code != 200:
        return _api_error(response, "Check title and design_type, then retry.")
    return {"design": _design_summary(response.json()["design"])}


@_with_auth
def export_design(design_id: str, format: str = "png") -> dict:
    if format not in EXPORT_FORMATS:
        return {
            "tool_name": "canva",
            "error": f"invalid format: {format}",
            "hint": f"format must be one of {', '.join(EXPORT_FORMATS)}.",
        }
    response = _api("POST", "/exports", json={"design_id": design_id, "format": {"type": format}})
    if response.status_code != 200:
        return _api_error(
            response, "design_id must be an id from canva_list_designs (e.g. DAF...). Call canva_list_designs first."
        )
    job = _wait_job(f"/exports/{response.json()['job']['id']}")
    if job.get("status") != "success":
        return {"tool_name": "canva", "error": f"export {job.get('status')}: {job.get('error')}", "design_id": design_id}

    GENERATED_DIR.mkdir(exist_ok=True)
    files = []
    for index, url in enumerate(job.get("urls", [])):
        path = GENERATED_DIR / f"canva_{design_id}_{index + 1}.{format}"
        download = requests.get(url, timeout=REQUEST_TIMEOUT)
        download.raise_for_status()
        path.write_bytes(download.content)
        files.append(f"generated/{path.name}")
    return {"design_id": design_id, "format": format, "files": files}


def _resolve_upload_path(file: str) -> Path | None:
    candidate = Path(file)
    candidates = [candidate] if candidate.is_absolute() else [
        COCO_DIR / candidate, *(d / candidate for d in UPLOAD_ALLOWED_DIRS)
    ]
    for path in candidates:
        path = path.resolve()
        if path.is_file() and any(d.resolve() in path.parents for d in UPLOAD_ALLOWED_DIRS):
            return path
    return None


@_with_auth
def upload_asset(file: str) -> dict:
    path = _resolve_upload_path(file)
    if path is None:
        return {
            "tool_name": "canva",
            "error": f"file not found: {file}",
            "hint": "Only files under generated/ or uploads/ can be uploaded. Pass e.g. generated/abc123.png.",
        }
    metadata = {"name_base64": base64.b64encode(path.stem[:50].encode()).decode()}
    response = _api(
        "POST",
        "/asset-uploads",
        data=path.read_bytes(),
        headers={
            "Content-Type": "application/octet-stream",
            "Asset-Upload-Metadata": json.dumps(metadata),
        },
    )
    if response.status_code != 200:
        return _api_error(response, "The file may be an unsupported type or too large.")
    job = _wait_job(f"/asset-uploads/{response.json()['job']['id']}")
    if job.get("status") != "success":
        return {"tool_name": "canva", "error": f"upload {job.get('status')}: {job.get('error')}", "file": file}
    asset = job.get("asset") or {}
    return {"asset_id": asset.get("id"), "name": asset.get("name"), "file": file}


CANVA_TOOL_LIST = [
    {
        "type": "function",
        "function": {
            "name": "canva_list_designs",
            "description": "List or search the user's Canva designs. Returns id, title and edit_url. Use this to find a design_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional search words for the design title."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "canva_create_design",
            "description": "Create a new empty Canva design and return its edit_url.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Design title."},
                    "design_type": {"type": "string", "enum": list(DESIGN_TYPES)},
                },
                "required": ["title", "design_type"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "canva_export_design",
            "description": "Export a Canva design to png, jpg or pdf and save it under generated/. design_id comes from canva_list_designs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "design_id": {"type": "string", "description": "Canva design id, e.g. DAFxxxxxxx."},
                    "format": {"type": "string", "enum": list(EXPORT_FORMATS)},
                },
                "required": ["design_id", "format"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "canva_upload_asset",
            "description": "Upload a local image file (under generated/ or uploads/) to the user's Canva uploads.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "Path such as generated/abc123.png."},
                },
                "required": ["file"],
            },
        },
    },
]

CANVA_TOOL_NAMES = {tool["function"]["name"] for tool in CANVA_TOOL_LIST}

CANVA_TOOL_HANDLERS = {
    "canva_list_designs": lambda args: list_designs(args.get("query") or None),
    "canva_create_design": lambda args: create_design(
        args["title"], args.get("design_type") or "presentation"
    ),
    "canva_export_design": lambda args: export_design(args["design_id"], args.get("format") or "png"),
    "canva_upload_asset": lambda args: upload_asset(args["file"]),
}
