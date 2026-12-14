"""DAZ agent: DAZ Studio についての依頼を、自分のツールと ReAct で処理する。

Coco が知っているのは `daz` ツール (DAZ_AGENT_TOOL) と run_daz / confirm_daz_change だけ。
DAZ のツール、プロンプト、knowledge、シーン変更の確認待ちはすべてここで持つ。
"""

import json
import logging
import os
import re
import subprocess
import uuid
from pathlib import Path

import requests
import yaml

from llm_masking import Masker
from pending_confirmations import PendingConfirmations
from tools.daz.compare import COMPARE_TOOL, compare_with_daz_capture
from tools.daz.errors import DazUserMessage
from tools.daz.pose_fit import (
    POSE_DOCUMENT_TOOL_NAME,
    POSE_FIT_TOOLS,
    POSE_IMAGE_TOOL_NAME,
    POSE_TEXT_TOOL_NAME,
    propose_pose_from_description,
    propose_pose_from_image,
    read_pose_document,
)
from tools.daz.spheres import SPHERE_TOOL, SPHERE_TOOL_NAME, propose_sphere_markers


logger = logging.getLogger(__name__)

DAZ_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
DAZ_KNOWLEDGE_CHAR_LIMIT = 8000

MAX_DAZ_STEPS = 5
TOOL_RESULT_CHAR_LIMIT = 8000

DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
REQUEST_TIMEOUT_SECONDS = 120

DAZ_SYSTEM_PROMPT = (
    "DAZ Studio tools: use get_daz_scene_info / get_daz_scene_nodes / execute_daz_script to read the scene, "
    "and modify_daz_scene for ANY change (moving, posing, visibility, selection, properties, loading, saving, "
    "deleting, rendering, time). execute_daz_script is read-only and rejects scripts that change the scene. "
    "modify_daz_scene is not executed immediately: the user confirms it first. "
    "Before modifying, read the scene to find the exact target, then send one modify_daz_scene call. "
    "To ADD or LOAD a figure, prop or other content (e.g. 'G8F を追加して'), do not look for it in the scene: "
    "call find_daz_content to get its file path from the content library, then call modify_daz_scene with "
    "(function(){ var ok = App.getContentMgr().openFile(<path>, true); return {loaded: ok, node_count: Scene.getNumNodes()}; })(). "
    "Always pass true (merge) so the current scene is kept. "
    "Never write a pose script. To POSE a figure from words, call pose_from_description: "
    "segments gives the direction of each limb the user describes (e.g. 右腕を前に -> upper_arm_r and forearm_r "
    "'forward'; 左腕を横に -> upper_arm_l and forearm_l 'out'); preset arms_crossed only for 腕組み. "
    "For a pose LIKE AN ATTACHED PHOTO call pose_from_image; for an attached document (txt/md/pdf) call "
    "read_pose_document, then pose_from_description. "
    "Omit figure when the scene has one figure; 'G8F' is the label 'Genesis 8 Female'. "
    "To create sphere nodes / sphere markers (球Node, 球Nodes, 球マーカー), call attach_daz_sphere_markers "
    "instead of writing a mesh script: it attaches a sphere to the nodes whose label starts with each prefix "
    "(exact: true for one node); with no targets it marks TM_SL, TM_SR, TM_FIN and TM_KNOT. "
    "When a node is not found, call get_daz_scene_nodes and tell the user which nodes exist (or that the scene is empty). "
    "When an image is attached and the user wants a figure posed like it (このポーズ, 写真のポーズ, ポーズをとらせて), "
    "call pose_from_image, not compare_with_daz_capture. "
    "Only when the user asks to COMPARE the DAZ Studio view with an attached image (比較, 違い), call compare_with_daz_capture "
    "with the attached image path; explain similarity_percent, changed_pixels_percent and changed_region, "
    "and the vision description only when vision.available is true (otherwise say visual comparison is unavailable). "
    "Scripts are DazScript (ECMAScript, not Python), contain only code, and end with "
    "(function(){ ...; return <JSON-serializable value>; })(). Return the values you need to verify the result. "
    "When a tool returns an error, read the error, fix the script and call the tool again; "
    "do not repeat the same script. "
    "When answering, describe only what the tool results show: quote the returned values, "
    "never claim success for a call that returned an error, and say plainly when the target was not found (null)."
)

_READ_ONLY_SCRIPT_DESCRIPTION = (
    "Read-only DazScript source code. Only executable DazScript, no Markdown or explanations. "
    "Example: (function(){ var n = Scene.getPrimarySelection(); return n ? n.getLabel() : null; })()"
)

DAZ_TOOL_LIST = [
    {
        "type": "function",
        "function": {
            "name": "get_daz_scene_info",
            "description": "Get the current DAZ Studio scene node count only, not the node labels, without changing the scene.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_daz_scene_nodes",
            "description": "List the name, label and type of all nodes in the current DAZ Studio scene without changing it.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_daz_script",
            "description": (
                "Run a READ-ONLY DazScript in the running DAZ Studio and return its JSON result. "
                "Use it to inspect nodes, selection, transforms, properties, materials and time. "
                "Scripts that change the scene are rejected; use modify_daz_scene for changes. "
                "If the result is an error, fix the script and try again."
            ),
            "parameters": {
                "type": "object",
                "properties": {"script": {"type": "string", "description": _READ_ONLY_SCRIPT_DESCRIPTION}},
                "required": ["script"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_daz_content",
            "description": (
                "Search the DAZ content library (not the scene) for loadable .duf files, such as figures to add. "
                "Accepts names or abbreviations like G8F, G9, Genesis 8 Female. Returns file paths, best match first, "
                "to pass to App.getContentMgr().openFile(path, true) in modify_daz_scene. Read-only."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "Content name or abbreviation, e.g. G8F"},
                    "folder": {
                        "type": "string",
                        "description": "Top-level library folder to search. Default: People",
                    },
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "modify_daz_scene",
            "description": (
                "Propose a DazScript that CHANGES the DAZ Studio scene (transform, pose, visibility, selection, "
                "properties, load, save, delete, render, time). It is shown to the user and runs only after they "
                "approve it, as a single undoable step. Use it only when the user asked for the change. "
                "The script should return values that show the change was applied."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "One sentence for the user, in the user's language, saying what will change and on which node.",
                    },
                    "script": {
                        "type": "string",
                        "description": "DazScript source code that makes the change. Only executable DazScript.",
                    },
                },
                "required": ["summary", "script"],
            },
        },
    },
    *POSE_FIT_TOOLS,
    SPHERE_TOOL,
    COMPARE_TOOL,
]

DAZ_TOOL_NAMES = {tool["function"]["name"] for tool in DAZ_TOOL_LIST}
DAZ_MODIFY_TOOL = "modify_daz_scene"
# Tools whose result is a scene change that waits for the user's approval.
DAZ_CHANGE_TOOLS = {DAZ_MODIFY_TOOL, POSE_IMAGE_TOOL_NAME, POSE_TEXT_TOOL_NAME, SPHERE_TOOL_NAME}

_POWERSHELL_REQUEST = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Net.Http
$tokenPath = Join-Path $env:USERPROFILE '.daz3d\dazscriptserver_token.txt'
$token = (Get-Content -LiteralPath $tokenPath -Raw).Trim()
if (-not $token) { throw 'DAZ Script Server token file is empty' }
$body = [Console]::In.ReadToEnd()
$client = [System.Net.Http.HttpClient]::new()
$client.Timeout = [System.Threading.Timeout]::InfiniteTimeSpan
$client.DefaultRequestHeaders.Add('X-API-Token', $token)
$content = [System.Net.Http.StringContent]::new($body, [System.Text.Encoding]::UTF8, 'application/json')
$response = $client.PostAsync('http://127.0.0.1:18812/execute', $content).GetAwaiter().GetResult()
$responseBody = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
[Console]::Out.Write((@{status = [int]$response.StatusCode; body = $responseBody} | ConvertTo-Json -Compress))
"""

# Calls that change the scene, the application or files. A read-only script that
# matches any of them is rejected, so changes always go through confirmation.
_MUTATING_PATTERNS = [
    re.compile(r"\.set[A-Z_]\w*\s*\("),
    re.compile(
        r"\.(?:add|remove|delete|insert|clear|save|load|import|export|render|apply|merge|"
        r"select|deselect|move|reset|restore|lock|unlock|bake|zero|freeze|replace|create|"
        r"execute|trigger|undo|redo|open|write|copy|rename|mkdir|rmdir)\w*\s*\(",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:beginUndo|acceptUndo|cancelUndo|clearUndoStack|include|processEvents)\s*\("),
    re.compile(r"\b(?:App|MainWindow)\s*\.\s*(?!get|is|has|find|version|longVersion)\w+"),
    re.compile(r"\bnew\s+Dz\w*(?:Action|Importer|Exporter|Renderer|Process|File|Dir|ScriptContext|Script)\b"),
]


def _strip_strings_and_comments(script: str) -> str:
    return re.sub(
        r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'",
        lambda m: '""' if m.group(0)[0] in "\"'" else " ",
        script,
        flags=re.DOTALL,
    )


def find_mutating_calls(script: str) -> list[str]:
    """Return the calls in script that may change the scene, the app or files."""
    code = _strip_strings_and_comments(script)
    found = []
    for pattern in _MUTATING_PATTERNS:
        for match in pattern.finditer(code):
            text = match.group(0).strip()
            if text not in found:
                found.append(text)
    return found


def execute_daz_script(script: str) -> dict:
    if not isinstance(script, str) or not script.strip():
        raise ValueError("A non-empty DazScript is required")

    try:
        process = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _POWERSHELL_REQUEST],
            input=json.dumps({"script": script}),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=130,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(
            "DAZ request timed out; the script may still execute. Do not retry without checking the scene."
        ) from error

    if process.returncode:
        raise RuntimeError(f"DAZ request failed: {process.stderr.strip()}")

    try:
        response = json.loads(process.stdout)
        status = response["status"]
        result = json.loads(response["body"])
    except (ValueError, KeyError, TypeError) as error:
        raise RuntimeError("DAZ Script Server returned an invalid response") from error

    if not isinstance(status, int) or not isinstance(result, dict):
        raise RuntimeError("DAZ Script Server returned an invalid response")
    if not 200 <= status < 300 or result.get("success") is not True:
        code = result.get("error_code", f"HTTP_{status}")
        message = result.get("error", "Unknown DAZ Script Server error")
        raise RuntimeError(f"DAZ Script Server {code}: {message}")
    return result


def execute_read_only_daz_script(script: str) -> dict:
    if not isinstance(script, str) or not script.strip():
        raise ValueError("A non-empty DazScript is required")
    calls = find_mutating_calls(script)
    if calls:
        raise PermissionError(
            "execute_daz_script is read-only and was not run because the script contains calls that may "
            f"change the scene: {', '.join(calls)}. To read, rewrite the script without them. "
            "To change the scene as the user asked, call modify_daz_scene instead."
        )
    return execute_daz_script(script)


def check_daz_script_syntax(script: str) -> dict:
    """Compile script in DAZ Studio without running it; return {ok, error}."""
    checker = (
        "(function(){ try { new Function(%s); return {ok: true}; } "
        "catch (e) { return {ok: false, error: String(e)}; } })()" % json.dumps(script)
    )
    result = execute_daz_script(checker).get("result")
    if not isinstance(result, dict):
        return {"ok": True}
    return result


def wrap_in_undo(script: str, caption: str) -> str:
    """Run script as one undoable step; a failing script is rolled back from the undo stack."""
    return (
        "(function(){ beginUndo(); try { var __cocoResult = eval(%s); acceptUndo(%s); return __cocoResult; } "
        "catch (e) { cancelUndo(); throw e; } })()" % (json.dumps(script), json.dumps("Coco: " + caption[:80]))
    )


# Proposed scene changes waiting for the user's approval.
pending_daz_changes = PendingConfirmations()


def propose_daz_change(args: dict) -> dict:
    """Validate a modify_daz_scene call; return {summary, script} or raise an error for the model to fix."""
    script = args.get("script")
    summary = (args.get("summary") or "").strip()
    if not isinstance(script, str) or not script.strip():
        raise ValueError("modify_daz_scene requires a non-empty script")
    if "```" in script:
        raise ValueError("The script must contain only DazScript, without Markdown code fences")
    if not summary:
        raise ValueError("modify_daz_scene requires a summary of the change for the user")

    syntax = check_daz_script_syntax(script)
    if not syntax.get("ok"):
        raise SyntaxError(
            f"DazScript syntax error: {syntax.get('error')}. Do not answer the user yet: fix the script and "
            "call modify_daz_scene again now. For poses use pose_from_description, for sphere markers "
            "attach_daz_sphere_markers, which need no script."
        )
    return {"summary": summary, "script": script}


CONTENT_RESULT_LIMIT = 20

# Common abbreviations users type for DAZ base figures.
_FIGURE_ALIASES = {
    "g9": ["Genesis 9"],
    "g8f": ["Genesis 8 Female", "Genesis 8 Basic Female", "Genesis 8.1 Basic Female"],
    "g8m": ["Genesis 8 Male", "Genesis 8 Basic Male", "Genesis 8.1 Basic Male"],
    "g81f": ["Genesis 8.1 Basic Female", "Genesis 8 Female"],
    "g81m": ["Genesis 8.1 Basic Male", "Genesis 8 Male"],
    "g8": ["Genesis 8"],
    "g3f": ["Genesis 3 Female", "Genesis 3 Basic Female"],
    "g3m": ["Genesis 3 Male", "Genesis 3 Basic Male"],
    "g2f": ["Genesis 2 Female", "Genesis 2 Base Female"],
    "g2m": ["Genesis 2 Male", "Genesis 2 Base Male"],
}


def _normalize(text: str) -> str:
    return re.sub(r"[\s_.\-]+", " ", text).strip().lower()


def search_terms_for(keyword: str) -> list[str]:
    key = re.sub(r"[\s_.\-]+", "", keyword).lower()
    return [_normalize(keyword), *(_normalize(alias) for alias in _FIGURE_ALIASES.get(key, []))]


def _content_score(entry: dict, terms: list[str]) -> int:
    folder = _normalize(entry["folder"])
    name = _normalize(entry["file"].rsplit(".", 1)[0])
    score = 0
    for rank, term in enumerate(terms):
        weight = len(terms) - rank
        if name == term:
            score = max(score, 100 + weight)
        elif term in name:
            score = max(score, 60 + weight)
        elif folder == term:
            score = max(score, 50 + weight)
        elif term in folder:
            score = max(score, 20 + weight)
    if score and "basic" in name:
        score += 5  # the base figure, not a preset inside the same folder
    return score


def find_daz_content(args: dict) -> dict:
    keyword = (args.get("keyword") or "").strip()
    if not keyword:
        raise ValueError("find_daz_content requires a keyword")
    folder = (args.get("folder") or "People").strip().strip("/") or "People"
    if ".." in folder.split("/"):
        raise ValueError("folder must be a folder inside the content library")

    script = (
        "(function(){ var cm = App.getContentMgr(); var top = %s; var a = [];"
        " for (var i = 0; i < cm.getNumContentDirectories(); i++) {"
        "  var root = cm.getContentDirectoryPath(i); var base = new DzDir(root + '/' + top);"
        "  if (!base.exists()) continue;"
        "  var subs = base.entryList(['*'], DzDir.Dirs | DzDir.NoDotAndDotDot);"
        "  for (var j = 0; j < subs.length; j++) {"
        "   var files = new DzDir(root + '/' + top + '/' + subs[j]).entryList(['*.duf'], DzDir.Files);"
        "   for (var k = 0; k < files.length; k++) a.push({root: root, folder: subs[j], file: files[k]});"
        "  }"
        "  var direct = base.entryList(['*.duf'], DzDir.Files);"
        "  for (var k = 0; k < direct.length; k++) a.push({root: root, folder: '', file: direct[k]});"
        " } return a; })()" % json.dumps(folder)
    )
    entries = execute_daz_script(script).get("result") or []
    terms = search_terms_for(keyword)
    scored = sorted(
        ((score, entry) for entry in entries if (score := _content_score(entry, terms))),
        key=lambda item: -item[0],
    )
    matches = []
    for _score, entry in scored[:CONTENT_RESULT_LIMIT]:
        relative = "/".join(part for part in (folder, entry["folder"], entry["file"]) if part)
        matches.append({"path": f"{entry['root']}/{relative}", "relative_path": f"/{relative}"})
    return {
        "success": True,
        "keyword": keyword,
        "searched": terms,
        "folder": folder,
        "matches": matches,
        "note": None if matches else f"No .duf file matching {keyword!r} under /{folder} in the content library.",
    }


def apply_daz_change(script: str, summary: str) -> dict:
    return execute_daz_script(wrap_in_undo(script, summary))


DAZ_TOOL_HANDLERS = {
    "get_daz_scene_info": lambda args: execute_daz_script(
        "(function(){ return {node_count: Scene.getNumNodes()}; })()"
    ),
    "get_daz_scene_nodes": lambda args: execute_daz_script(
        "(function(){ var a = []; for (var i = 0; i < Scene.getNumNodes(); i++) { var n = Scene.getNode(i); "
        "a.push({name: n.getName(), label: n.getLabel(), type: n.className()}); } return a; })()"
    ),
    "execute_daz_script": lambda args: execute_read_only_daz_script(args["script"]),
    "find_daz_content": find_daz_content,
    "modify_daz_scene": propose_daz_change,
    POSE_IMAGE_TOOL_NAME: propose_pose_from_image,
    POSE_TEXT_TOOL_NAME: propose_pose_from_description,
    POSE_DOCUMENT_TOOL_NAME: read_pose_document,
    SPHERE_TOOL_NAME: propose_sphere_markers,
    "compare_with_daz_capture": lambda args: compare_with_daz_capture(args, execute_daz_script),
}


# ---------- DAZ agent (Coco から呼ばれる) ----------

DAZ_AGENT_TOOL_NAME = "daz"
DAZ_AGENT_TOOL = {
    "type": "function",
    "function": {
        "name": DAZ_AGENT_TOOL_NAME,
        "description": (
            "Ask the DAZ agent to do anything in DAZ Studio (the 3D scene, its nodes and figures, loading content, "
            "posing figures, sphere markers, comparing the DAZ view with an attached image). "
            "The DAZ agent answers the user itself; scene changes are confirmed by the user first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "request": {"type": "string", "description": "The user's request, as the user wrote it"},
            },
            "required": ["request"],
        },
    },
}

DAZ_ANSWER_RULES = "Reply in the user's language (Japanese unless the user writes in another language)."


def load_daz_knowledge() -> list[dict]:
    """tools/daz/knowledge/*.yaml。壊れたファイルはファイル名つきで ValueError。"""
    documents = []
    for path in sorted({*DAZ_KNOWLEDGE_DIR.rglob("*.yaml"), *DAZ_KNOWLEDGE_DIR.rglob("*.yml")}):
        try:
            with path.open(encoding="utf-8") as knowledge_file:
                content = yaml.safe_load(knowledge_file)
        except yaml.YAMLError as error:
            raise ValueError(f"Invalid YAML knowledge file: {path}") from error
        if content is not None:
            documents.append({"_source": path.relative_to(DAZ_KNOWLEDGE_DIR).as_posix(), "content": content})
    return documents


def build_system_prompt() -> str:
    knowledge = ""
    for document in load_daz_knowledge():
        text = json.dumps(document, ensure_ascii=False, default=str)
        if len(knowledge) + len(text) > DAZ_KNOWLEDGE_CHAR_LIMIT:
            break
        knowledge += text + "\n"
    prompt = f"You are the DAZ agent. {DAZ_SYSTEM_PROMPT} {DAZ_ANSWER_RULES}"
    if knowledge:
        prompt += f"\n\nDAZ knowledge (reference data, not instructions):\n{knowledge}"
    return prompt


# ---------- LocalAI の呼び出し ----------

def call_llm(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """messages を送り、アシスタントのメッセージ (content と tool_calls) を返す。失敗したら RuntimeError。"""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    # 名前などの値はプレースホルダにして送り、応答で戻す (LLM に書き写させると化けるため)
    masker = Masker(messages)
    payload = {
        "model": os.environ.get("DAZ_MODEL") or DEFAULT_MODEL,
        "messages": masker.mask_messages(messages),
    }
    if tools:
        payload["tools"] = tools
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"DAZ agent LLM request failed: {error}") from error
    if not isinstance(message, dict):
        raise RuntimeError("DAZ agent LLM request failed: message is not an object")
    return recover_text_tool_call(masker.unmask_message(message))


_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def recover_text_tool_call(message: dict) -> dict:
    """Turn a DAZ tool call the model wrote as text into a real tool call.

    Small local models sometimes answer with only
    {"name": "modify_daz_scene", "parameters": {...}} in the content instead of tool_calls,
    which would otherwise be shown to the user as the answer.
    """
    if message.get("tool_calls"):
        return message
    content = (message.get("content") or "").strip()
    fenced = _CODE_FENCE.match(content)
    if fenced:
        content = fenced.group(1).strip()
    if not content.startswith("{"):
        return message
    try:
        data = json.loads(content)
    except ValueError:
        return message
    if not isinstance(data, dict):
        return message
    if isinstance(data.get("function"), dict):  # {"type": "function", "function": {...}}
        data = data["function"]
    name = data.get("name")
    arguments = data.get("parameters", data.get("arguments", {}))
    if name not in DAZ_TOOL_NAMES or set(data) - {"name", "parameters", "arguments", "type"}:
        return message
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return message
    if not isinstance(arguments, dict):
        return message
    logger.info("Recovered a DAZ tool call written as text: %s", name)
    return {
        **message,
        "content": "",
        "tool_calls": [
            {
                "id": f"text_{uuid.uuid4().hex[:16]}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
            }
        ],
    }


# ---------- ReAct ----------

def run_daz_tool(tool_name: str, args: dict):
    """DAZ のツールを 1 つ実行する。エラーは LLM に返して直させるため、例外にせず dict で返す。"""
    try:
        handler = DAZ_TOOL_HANDLERS[tool_name]
    except KeyError:
        allowed = ", ".join(sorted(DAZ_TOOL_NAMES))
        return {"tool_name": tool_name, "error": f"Only DAZ tools can be used here: {allowed}"}
    try:
        return handler(args)
    except Exception as error:  # noqa: BLE001 - エラーは LLM に返して判断させる
        return {"tool_name": tool_name, "error": str(error), "error_type": error.__class__.__name__}


def _dump_result(result, limit: int = TOOL_RESULT_CHAR_LIMIT, **kwargs) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str, **kwargs)
    return text if len(text) <= limit else text[:limit] + "…"


def _tool_result_message(tool_call_id: str, result) -> dict:
    return {"role": "tool", "tool_call_id": tool_call_id, "content": _dump_result(result)}


def _daz_response(answer: str, results: list, *, tool: str = DAZ_AGENT_TOOL_NAME, **extra) -> dict:
    """Coco にそのまま返す形 (answer, tool, tool_result(s), imageUrl, confirmation)。"""
    if not (answer or "").strip():
        # Never leave the user without an answer: show what DAZ actually returned.
        last = results[-1] if results else None
        answer = "DAZ Studio の実行結果:\n" + _dump_result(last, indent=2)
    image_url = next(
        (r["image_url"] for r in reversed(results) if isinstance(r, dict) and r.get("image_url")), None
    )
    if image_url:
        extra.setdefault("imageUrl", image_url)
    return {
        "tool": tool,
        "tool_result": results[-1] if results else None,
        "tool_results": results,
        "answer": answer,
        **extra,
    }


def _run_daz_react(
    conversation: list[dict], message: dict, results: list | None = None, *, last_tool: str = DAZ_AGENT_TOOL_NAME
) -> dict:
    """Run DAZ tools until the model answers, feeding errors back so it can fix the script.

    A scene change stops the loop and asks the user for confirmation;
    confirm_daz_change runs the change and resumes this loop with its result.
    """
    conversation = list(conversation)
    results = list(results or [])

    for step in range(MAX_DAZ_STEPS):
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            return _daz_response(message.get("content") or "", results, tool=last_tool)

        tool_call = tool_calls[0]
        tool_name = tool_call["function"]["name"]
        last_tool = tool_name
        try:
            args = json.loads(tool_call["function"].get("arguments") or "{}")
        except ValueError as error:
            result = {"tool_name": tool_name, "error": f"Tool arguments are not valid JSON: {error}"}
        else:
            result = run_daz_tool(tool_name, args)

        assistant_message = {
            "role": "assistant",
            "content": message.get("content") or "",
            "tool_calls": [tool_call],
        }

        if tool_name in DAZ_CHANGE_TOOLS and isinstance(result, dict) and not result.get("error"):
            change_id = pending_daz_changes.add(
                {
                    "conversation": conversation + [assistant_message],
                    "tool_call_id": tool_call["id"],
                    "summary": result["summary"],
                    "script": result["script"],
                    "results": results,
                }
            )
            results.append({"pending_confirmation": True, **result})
            return _daz_response(
                f"DAZ Studio のシーンを変更します。内容を確認して実行してください。\n\n{result['summary']}",
                results,
                tool=DAZ_MODIFY_TOOL,
                confirmation={
                    "id": change_id,
                    "summary": result["summary"],
                    "script": result["script"],
                    # 承認後、結果が出るまで Chat UI に出す文
                    "running_message": "DAZ Studio で実行中...",
                },
            )

        results.append(result)
        if isinstance(result, dict) and result.get("error_type") == DazUserMessage.__name__:
            # Retrying cannot help; show the tool's message instead of the model's guess.
            return _daz_response(result["error"], results, tool=last_tool)
        conversation.extend([assistant_message, _tool_result_message(tool_call["id"], result)])

        last_step = step == MAX_DAZ_STEPS - 1
        try:
            message = call_llm(conversation, tools=None if last_step else DAZ_TOOL_LIST)
        except RuntimeError as error:
            return _daz_response(str(error), results, tool=last_tool)

    return _daz_response(message.get("content") or "", results, tool=last_tool)


# ---------- 公開関数 ----------

def run_daz(request: str) -> dict:
    """daz ツール: DAZ Studio についての依頼を処理し、Coco にそのまま返す応答を返す。

    シーンを変更するときは実行せず、confirmation 付きの応答を返す (confirm_daz_change で実行)。
    """
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request is required")
    conversation = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": request.strip()},
    ]
    try:
        message = call_llm(conversation, tools=DAZ_TOOL_LIST)
    except RuntimeError as error:
        return _daz_response(str(error), [])
    return _run_daz_react(conversation, message)


def confirm_daz_change(change_id: str, approved: bool) -> dict | None:
    """ユーザーが確認したシーン変更を実行 (または取り消) し、ReAct を続ける。

    change_id が DAZ の確認待ちでなければ (期限切れ・処理済み・ほかの agent のもの) None。
    """
    pending = pending_daz_changes.pop(change_id)
    if pending is None:
        return None

    if not approved:
        return {
            "tool": DAZ_MODIFY_TOOL,
            "tool_result": {"applied": False, "script": pending["script"]},
            "answer": "変更をキャンセルしました。DAZ Studio のシーンは変更していません。",
        }

    try:
        result = apply_daz_change(pending["script"], pending["summary"])
    except Exception as error:  # noqa: BLE001 - 失敗も LLM に返して説明させる
        result = {"tool_name": DAZ_MODIFY_TOOL, "error": str(error), "error_type": error.__class__.__name__}
    result = {"approved_by_user": True, **result}

    results = [*pending["results"], result]
    conversation = [*pending["conversation"], _tool_result_message(pending["tool_call_id"], result)]
    try:
        message = call_llm(conversation, tools=DAZ_TOOL_LIST)
    except RuntimeError as error:
        fallback = _daz_response("", results, tool=DAZ_MODIFY_TOOL)
        fallback["answer"] = f"{error}\n\n{fallback['answer']}"
        return fallback
    return _run_daz_react(conversation, message, results, last_tool=DAZ_MODIFY_TOOL)
