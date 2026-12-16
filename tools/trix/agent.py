"""Trix agent: answer requests about the dimensions of media attached in chat."""

import json
import logging
import os
import re
import uuid
from pathlib import Path

import requests

from llm_masking import Masker
from tools.trix.tools.aspect_ratio import ASPECT_RATIO_TOOL, get_media_aspect_ratio
from tools.trix.tools.nearest_aspect_ratio import NEAREST_ASPECT_RATIO_TOOL, get_nearest_aspect_ratio

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 120
DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
DEFAULT_MODE = "workflow"
AGENT_MAX_STEPS = 5
ASPECT_RATIO_TOOL_NAME = ASPECT_RATIO_TOOL["function"]["name"]
NEAREST_ASPECT_RATIO_TOOL_NAME = NEAREST_ASPECT_RATIO_TOOL["function"]["name"]
CONFIGURATIONS_DIR = Path(__file__).resolve().parent / "configurations"
CONFIGURATION_SUFFIXES = {".md", ".json", ".yaml", ".yml"}
SKIPPED_FILE_NAMES = {"README.md"}
# configurations/workflows/ の手順書は agent モードでだけプロンプトに入れる。
# workflow モードでは順番をコードが決めるので不要。
WORKFLOWS_DIR_NAME = "workflows"

TRIX_BASE_SYSTEM_PROMPT = (
    "あなたは Trix です。Chat UI に添付された画像や動画について、寸法や縦横比を答えます。"
    "縦横比を求める依頼では、ユーザーメッセージ内の「添付ファイル」一覧から対象ファイルのパスを"
    "正確にコピーし、get_media_aspect_ratio を呼び出してください。"
    "ファイルが添付されていない、または一覧にパスがない場合は、添付を依頼してください。"
    "ツールの結果だけを根拠に回答し、縦横比は幅:高さと幅÷高さの両方を示してください。"
)


def _configuration_files(include_workflows: bool = False) -> list[Path]:
    if not CONFIGURATIONS_DIR.is_dir():
        raise FileNotFoundError(f"Trix configurations directory not found: {CONFIGURATIONS_DIR}")
    return sorted(
        path
        for path in CONFIGURATIONS_DIR.rglob("*")
        if path.is_file()
        and path.suffix.lower() in CONFIGURATION_SUFFIXES
        and path.name not in SKIPPED_FILE_NAMES
        and (include_workflows or path.relative_to(CONFIGURATIONS_DIR).parts[0] != WORKFLOWS_DIR_NAME)
    )


def build_system_prompt(include_workflows: bool = False) -> str:
    """Build Trix's prompt from its base instructions and recursive configuration tree.

    include_workflows adds the step-by-step instructions under configurations/workflows/ (agent mode).
    """
    sections = [TRIX_BASE_SYSTEM_PROMPT]
    for path in _configuration_files(include_workflows):
        text = path.read_text(encoding="utf-8").strip()
        if text:
            relative_path = path.relative_to(CONFIGURATIONS_DIR).as_posix()
            sections.append(f"<!-- {relative_path} -->\n{text}")
    return "\n\n".join(sections)


TRIX_SYSTEM_PROMPT = build_system_prompt()
TRIX_AGENT_MODE_SYSTEM_PROMPT = build_system_prompt(include_workflows=True)
TRIX_OWN_TOOL_LIST = [ASPECT_RATIO_TOOL, NEAREST_ASPECT_RATIO_TOOL]
TRIX_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in TRIX_OWN_TOOL_LIST}
TRIX_OWN_TOOL_HANDLERS = {
    ASPECT_RATIO_TOOL_NAME: get_media_aspect_ratio,
    NEAREST_ASPECT_RATIO_TOOL_NAME: get_nearest_aspect_ratio,
}
_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class TrixAgent:
    name = "trix"
    system_prompt = TRIX_SYSTEM_PROMPT
    tool_spec = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Ask Trix about an image or video attached in this chat. Trix can read its dimensions "
                "and calculate its aspect ratio."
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


TRIX_AGENT_TOOL = TrixAgent.tool_spec
TRIX_AGENT_TOOL_NAME = TrixAgent.name


def call_llm(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """Send messages to LocalAI and return the assistant message."""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    masker = Masker(messages)
    payload = {
        "model": os.environ.get("TRIX_MODEL") or DEFAULT_MODEL,
        "messages": masker.mask_messages(messages),
    }
    if tools:
        payload["tools"] = tools
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Trix LLM request failed: {error}") from error
    if not isinstance(message, dict):
        raise RuntimeError("Trix LLM request failed: message is not an object")
    return _recover_text_tool_call(masker.unmask_message(message))


def _recover_text_tool_call(message: dict) -> dict:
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
    if isinstance(data.get("function"), dict):
        data = data["function"]
    name = data.get("name")
    arguments = data.get("parameters", data.get("arguments", {}))
    if (
        not isinstance(name, str)
        or name not in TRIX_OWN_TOOL_NAMES
        or set(data) - {"name", "parameters", "arguments", "type"}
    ):
        return message
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return message
    if not isinstance(arguments, dict):
        return message
    logger.info("Recovered a Trix tool call written as text: %s", name)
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


def run_trix_tool(tool_name: str, args: dict) -> dict:
    """Run a Trix-owned tool and return tool errors as structured results."""
    handler = TRIX_OWN_TOOL_HANDLERS.get(tool_name)
    if handler is None:
        allowed = ", ".join(sorted(TRIX_OWN_TOOL_NAMES))
        return {"tool_name": tool_name, "error": f"Only these tools can be used: {allowed}"}
    try:
        return handler(args)
    except Exception as error:
        return {"tool_name": tool_name, "error": str(error), "error_type": error.__class__.__name__}


def _response(answer: str, results: list) -> dict:
    return {
        "tool": TRIX_AGENT_TOOL_NAME,
        "tool_result": results[-1] if results else None,
        "tool_results": results,
        "answer": answer,
    }


def _run_tool_call(tool_call: dict) -> dict:
    """Run one tool call from the LLM, turning bad arguments into an error result."""
    tool_name = tool_call.get("function", {}).get("name", "")
    try:
        args = json.loads(tool_call.get("function", {}).get("arguments") or "{}")
    except ValueError as error:
        return {"tool_name": tool_name, "error": f"Tool arguments are not valid JSON: {error}"}
    return run_trix_tool(tool_name, args if isinstance(args, dict) else {})


def _run_workflow(request: str) -> dict:
    """Workflow: the code fixes the order of steps; the LLM only picks the file.

    1. LLM   : choose the attached file and call get_media_aspect_ratio (the only tool offered)
    2. code  : run get_media_aspect_ratio
    3. code  : always pass its ratio to get_nearest_aspect_ratio
    4. code  : build the answer from both results
    """
    messages = [
        {"role": "system", "content": TrixAgent.system_prompt},
        {"role": "user", "content": request},
    ]
    try:
        message = call_llm(messages, tools=[ASPECT_RATIO_TOOL])
    except RuntimeError as error:
        return _response(str(error), [])

    tool_calls = message.get("tool_calls") or []
    if not tool_calls:
        return _response((message.get("content") or "").strip(), [])

    tool_name = tool_calls[0].get("function", {}).get("name", "")
    if tool_name != ASPECT_RATIO_TOOL_NAME:
        error = {"tool_name": tool_name, "error": f"In workflow mode only {ASPECT_RATIO_TOOL_NAME} can be called"}
        return _response(error["error"], [error])

    media = _run_tool_call(tool_calls[0])
    if media.get("error"):
        return _response(media["error"], [media])

    nearest = run_trix_tool(NEAREST_ASPECT_RATIO_TOOL_NAME, {"ratio": media["ratio"]})
    if nearest.get("error"):
        return _response(nearest["error"], [media, nearest])

    answer = (
        f"{media['file']}: {media['width']} × {media['height']} px\n"
        f"縦横比: {media['aspect_ratio']} (≒{nearest['nearest_aspect_ratio']}, 幅÷高さ {media['ratio']:.6g})"
    )
    return _response(answer, [media, nearest])


def _run_agent(request: str) -> dict:
    """Agent: the LLM chooses which tool to call next, and when to stop.

    loop:
      LLM   : call any of the tools, or answer in text
      code  : run the tools it asked for and hand the results back
    until the LLM answers in text (or AGENT_MAX_STEPS is reached)
    """
    messages = [
        {"role": "system", "content": TRIX_AGENT_MODE_SYSTEM_PROMPT},
        {"role": "user", "content": request},
    ]
    results = []
    for step in range(1, AGENT_MAX_STEPS + 1):
        try:
            message = call_llm(messages, tools=TRIX_OWN_TOOL_LIST)
        except RuntimeError as error:
            return _response(str(error), results)

        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            return _response((message.get("content") or "").strip(), results)

        messages.append({"role": "assistant", "content": message.get("content") or "", "tool_calls": tool_calls})
        for tool_call in tool_calls:
            result = _run_tool_call(tool_call)
            logger.info("Trix agent step %d: %s -> %s", step, tool_call.get("function", {}).get("name"), result)
            results.append(result)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.get("id", ""),
                    "name": tool_call.get("function", {}).get("name", ""),
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    return _response(f"Trix stopped after {AGENT_MAX_STEPS} tool steps without a final answer", results)


def run_trix(request: str) -> dict:
    """Answer a request about an attached file, in the mode set by TRIX_MODE (workflow or agent)."""
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request is required")

    mode = (os.environ.get("TRIX_MODE") or DEFAULT_MODE).strip().lower()
    if mode == "agent":
        return _run_agent(request.strip())
    if mode != "workflow":
        logger.warning("Unknown TRIX_MODE %r; using workflow", mode)
    return _run_workflow(request.strip())
