import json
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

from tools.daz.compare import COMPARE_TOOL, compare_with_daz_capture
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


DAZ_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"

MAX_DAZ_STEPS = 5
PENDING_CHANGE_TTL_SECONDS = 15 * 60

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


class PendingDazChanges:
    """Proposed scene changes waiting for the user's approval, kept in memory."""

    def __init__(self, ttl_seconds: float = PENDING_CHANGE_TTL_SECONDS):
        self._ttl = ttl_seconds
        self._items: dict[str, dict] = {}
        self._lock = threading.Lock()

    def add(self, item: dict) -> str:
        change_id = uuid.uuid4().hex
        with self._lock:
            self._purge()
            self._items[change_id] = {**item, "created_at": time.time()}
        return change_id

    def pop(self, change_id: str) -> dict | None:
        """Remove and return the change, so it can be run at most once."""
        with self._lock:
            self._purge()
            return self._items.pop(change_id, None)

    def _purge(self) -> None:
        now = time.time()
        for key in [k for k, v in self._items.items() if now - v["created_at"] > self._ttl]:
            del self._items[key]


pending_daz_changes = PendingDazChanges()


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
