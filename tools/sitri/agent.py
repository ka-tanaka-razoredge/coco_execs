"""Sitri agent: Database pc (192.168.10.8:1564 の sitri) の使い手。

Coco が知っているのは `sitri` ツール (SITRI_AGENT_TOOL) と run_sitri だけ。
query_pc ツール、プロンプト、ReAct はすべてここで持つ。Database pc は読み取り専用 (SELECT / WITH のみ)。
"""

import json
import logging
import os
import re
import uuid

import requests

from llm_masking import Masker
from tools.sitri.helpers.configuration_loader import build_knowledge_prompt, build_system_prompt
from tools.sitri.tools.query_pc import call_pc


logger = logging.getLogger(__name__)

MAX_SITRI_TOOL_STEPS = 10
TOOL_RESULT_CHAR_LIMIT = 8000

DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
REQUEST_TIMEOUT_SECONDS = 120


class SitriUserMessage(Exception):
    """LLM に再試行させても直らないエラー (接続)。LLM を呼ばず、この文をそのまま答えにする。"""


def _query_pc(query: str):
    """Database pc に SQL を投げる。接続のエラーは SitriUserMessage にする (SQL の誤りは LLM に直させる)。"""
    try:
        return call_pc(query)
    except requests.RequestException as error:
        raise SitriUserMessage(f"Database pc (sitri) に接続できませんでした ({error})。") from error


# ---------- Sitri 自身のツール (Coco には見せない) ----------

SITRI_OWN_TOOL_LIST = [
    {
        "type": "function",
        "function": {
            "name": "query_pc",
            "description": (
                "Query the PC information database. The query argument must be SQL and must start with "
                "SELECT or WITH. Never pass natural language."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Read-only SQL only. Must start with SELECT or WITH. Example: SELECT * FROM tags LIMIT 10",
                    }
                },
                "required": ["query"],
            },
        },
    },
]

SITRI_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in SITRI_OWN_TOOL_LIST}


def has_tool_mark(request: str) -> bool:
    """依頼文に Sitri のツールの符帳 (`#query_pc`) があるか。`#query_pc2` のように名前が続くものは別物とみなす。"""
    return any(
        re.search(rf"#{re.escape(name)}(?![A-Za-z0-9_])", request) is not None
        for name in SITRI_OWN_TOOL_NAMES
    )


def _required(args: dict, name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    return value.strip()


SITRI_OWN_TOOL_HANDLERS = {
    "query_pc": lambda args: _query_pc(_required(args, "query")),
}


def run_sitri_tool(tool_name: str, args: dict):
    """Sitri のツールを 1 つ実行する。エラーは LLM に返して直させるため、例外にせず dict で返す。"""
    handler = SITRI_OWN_TOOL_HANDLERS.get(tool_name)
    if handler is None:
        allowed = ", ".join(sorted(SITRI_OWN_TOOL_NAMES))
        return {"tool_name": tool_name, "error": f"Only these tools can be used: {allowed}"}
    try:
        return handler(args)
    except Exception as error:  # noqa: BLE001 - エラーは LLM に返して判断させる
        return {"tool_name": tool_name, "error": str(error), "error_type": error.__class__.__name__}


# ---------- Coco に見せるツール ----------

class SitriAgent:
    name = "sitri"
    # 本文は configurations/ から作る。Sitri の LLM 呼び出しにだけ渡す
    # Database pc を調べるとき (#query_pc): SITRI.md, rules/, knowledge/
    system_prompt = build_system_prompt()
    # ツールの指定がないとき: KNOWLEDGE_MODE.md, knowledge/
    knowledge_prompt = build_knowledge_prompt()

    tool_spec = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Ask Sitri about the PC information database (Database pc): Sitri writes read-only SQL, "
                "queries the database and answers. Read-only: Sitri cannot change the database."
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


SITRI_AGENT_TOOL = SitriAgent.tool_spec
SITRI_AGENT_TOOL_NAME = SitriAgent.name

# Sitri を使えるのは `/tools sitri <依頼>` だけ。それ以外 (Coco の LLM が選んだときなど) はこの文を返す
SITRI_TOOLS_COMMAND_ONLY_MESSAGE = (
    "Sitri を使うには `/tools sitri <依頼>` と指定してください。"
    "Database pc を調べるときは依頼文に `#query_pc` を付けてください。"
)
KNOWLEDGE_NOT_FOUND_MESSAGE = (
    "knowledge にありません。Database pc を調べるときは依頼文に #query_pc を付けてください。"
)


def sitri_tools_command_only() -> dict:
    """/tools sitri 以外から呼ばれたときの答え (Sitri の LLM は呼ばない)。"""
    return {
        "tool": SITRI_AGENT_TOOL_NAME,
        "tool_result": None,
        "tool_results": [],
        "answer": SITRI_TOOLS_COMMAND_ONLY_MESSAGE,
    }


# ---------- LocalAI の呼び出し ----------

def call_llm(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """messages を送り、アシスタントのメッセージ (content と tool_calls) を返す。失敗したら RuntimeError。"""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    # 名前などの値はプレースホルダにして送り、応答で戻す (LLM に書き写させると化けるため)
    masker = Masker(messages)
    payload = {
        "model": os.environ.get("SITRI_MODEL") or DEFAULT_MODEL,
        "messages": masker.mask_messages(messages),
    }
    if tools:
        payload["tools"] = tools
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Sitri LLM request failed: {error}") from error
    if not isinstance(message, dict):
        raise RuntimeError("Sitri LLM request failed: message is not an object")
    return recover_text_tool_call(masker.unmask_message(message))


_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def recover_text_tool_call(message: dict) -> dict:
    """モデルが tool_calls ではなく本文に {"name": ..., "parameters": {...}} と書いたツール呼び出しを直す。"""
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
    if name not in SITRI_OWN_TOOL_NAMES or set(data) - {"name", "parameters", "arguments", "type"}:
        return message
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return message
    if not isinstance(arguments, dict):
        return message
    logger.info("Recovered a Sitri tool call written as text: %s", name)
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

def _dump_result(result) -> str:
    # DB の日時などが JSON にならないときのため default=str
    text = json.dumps(result, ensure_ascii=False, default=str)
    return text if len(text) <= TOOL_RESULT_CHAR_LIMIT else text[:TOOL_RESULT_CHAR_LIMIT] + "…"


def _response(answer: str, results: list) -> dict:
    """Coco にそのまま返す形。"""
    return {
        "tool": SITRI_AGENT_TOOL_NAME,
        "tool_result": results[-1] if results else None,
        "tool_results": results,
        "answer": answer,
    }


def run_sitri(request: str) -> dict:
    """sitri ツール (`/tools sitri <依頼>`)。

    - 符帳 `#query_pc` なし: knowledge だけで答える (LLM を 1 回、ツールなしで呼ぶ。Database pc は調べない)
    - 符帳 `#query_pc` あり: Sitri のプロンプトと Sitri のツールで ReAct を回し、Database pc を調べて答える
    """
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request is required")
    if not has_tool_mark(request):
        return _answer_from_knowledge(request.strip())
    return _run_query_pc_react(request.strip())


def _answer_from_knowledge(request: str) -> dict:
    messages = [
        {"role": "system", "content": SitriAgent.knowledge_prompt},
        {"role": "user", "content": request},
    ]
    try:
        message = call_llm(messages)
    except RuntimeError as error:
        return _response(str(error), [])
    if message.get("tool_calls"):
        # ツールは渡していないが、本文に JSON でツール呼び出しを書かれたとき (recover_text_tool_call が拾う)
        return _response(KNOWLEDGE_NOT_FOUND_MESSAGE, [])
    return _response((message.get("content") or "").strip() or KNOWLEDGE_NOT_FOUND_MESSAGE, [])


def _run_query_pc_react(request: str) -> dict:
    messages = [
        {"role": "system", "content": SitriAgent.system_prompt},
        {"role": "user", "content": request.strip()},
    ]
    results = []
    for step in range(MAX_SITRI_TOOL_STEPS):
        # 最後の回はツールを渡さず、ここまでの結果で答えさせる
        step_tools = SITRI_OWN_TOOL_LIST if step < MAX_SITRI_TOOL_STEPS - 1 else None
        try:
            message = call_llm(messages, tools=step_tools)
        except RuntimeError as error:
            return _response(str(error), results)
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            return _response((message.get("content") or "").strip(), results)

        tool_call = tool_calls[0]
        tool_name = tool_call.get("function", {}).get("name", "")
        try:
            args = json.loads(tool_call.get("function", {}).get("arguments") or "{}")
        except ValueError as error:
            result = {"tool_name": tool_name, "error": f"Tool arguments are not valid JSON: {error}"}
        else:
            result = run_sitri_tool(tool_name, args if isinstance(args, dict) else {})
        results.append(result)
        if isinstance(result, dict) and result.get("error_type") == SitriUserMessage.__name__:
            # 接続のエラーは再試行しても直らないので、エラーの文をそのまま答えにする
            return _response(result["error"], results)
        messages += [
            {"role": "assistant", "content": message.get("content") or "", "tool_calls": [tool_call]},
            {
                "role": "tool",
                "tool_call_id": tool_call.get("id") or f"call_{step}",
                "content": _dump_result(result),
            },
        ]

    # ここには来ない (最後の回はツールを渡していない) が、tool_calls を返されたときのため
    return _response("", results)
