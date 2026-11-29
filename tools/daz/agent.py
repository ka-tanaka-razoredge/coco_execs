import json
import subprocess
from pathlib import Path


DAZ_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"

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
            "description": "List labels of all nodes in the current DAZ Studio scene without changing it.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_daz_script",
            "description": "Execute DazScript source code in the running DAZ Studio. Use get_daz_scene_info for node counts and get_daz_scene_nodes for node labels. Make changes only when explicitly requested. Return JSON-serializable values. The script must contain only executable DazScript, with no Markdown or explanatory text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "script": {"type": "string", "description": "DazScript source code to execute in DAZ Studio."}
                },
                "required": ["script"],
            },
        },
    },
]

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


DAZ_TOOL_HANDLERS = {
    "get_daz_scene_info": lambda args: execute_daz_script(
        "(function(){ return {node_count: Scene.getNumNodes()}; })()"
    ),
    "get_daz_scene_nodes": lambda args: execute_daz_script(
        "(function(){ var labels = []; for (var i = 0; i < Scene.getNumNodes(); i++) "
        "labels.push(Scene.getNode(i).getLabel()); return labels; })()"
    ),
    "execute_daz_script": lambda args: execute_daz_script(args["script"]),
}
