"""Shiki agent: wiki_it (DokuWiki) の使い手。

Coco が知っているのは `shiki` ツール (SHIKI_AGENT_TOOL) と run_shiki だけ。
wiki_it のツール (get_wiki_it_page / list_wiki_it_pages / search_wiki_it)、
ブックマークのツール (list_wiki_it_bookmarks: knowledge/shiki_00000100.md の「bookmarks on wiki_it」節の一覧をそのまま答えにする)、
knowledge のツール (search_shiki_knowledge: knowledge/*.md の節をキーワードで探す)、
ツール一覧のツール (list_shiki_tools: Shiki または Rachael のツールの一覧をそのまま答えにし、Chat UI のカードも付ける)、
プロンプト、ReAct はすべてここで持つ。wiki_it は読み取り専用。
配下の agent Rachael (tools/rachael/、AI Agent System の知見) を呼んだら、Rachael の答えを Shiki の LLM で
まとめ直さずにそのまま返す (Kyoko と Nabiki の関係と同じ)。
接続先と認証は環境変数 WIKI_IT_URL / WIKI_IT_USER / WIKI_IT_PASSWORD を使う。
"""

import json
import logging
import os
import re
import uuid
from pathlib import Path
from xmlrpc.client import Fault, ProtocolError

import requests

from llm_masking import Masker
from tools.shiki.helpers.configuration_loader import build_system_prompt, load_sections
from tools.shiki.tools.knowledge_reader import KnowledgeReader
from tools.shiki.tools.list_shiki_tools import (
    LIST_SHIKI_TOOLS_NAME,
    LIST_SHIKI_TOOLS_TOOL_SPEC,
    RACHAEL_NAME,
    SHIKI_AGENT_TOOL_LIST,
    format_shiki_tools,
    list_shiki_tools,
    tool_cards,
)
from tools.shiki.tools.rachael.agent import run_rachael
from tools.shiki.tools.wiki_it import WikiIt
from tools.shiki.tools.wiki_it_helper import WikiItHelper


logger = logging.getLogger(__name__)

MAX_SHIKI_TOOL_STEPS = 10
TOOL_RESULT_CHAR_LIMIT = 8000

DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
REQUEST_TIMEOUT_SECONDS = 120

_wiki_it_client: WikiIt | None = None


class ShikiUserMessage(Exception):
    """LLM に再試行させても直らないエラー (設定・ログイン・接続)。LLM を呼ばず、この文をそのまま答えにする。"""


def get_wiki_it() -> WikiIt:
    global _wiki_it_client

    if _wiki_it_client is None:
        settings = {
            name: os.environ.get(name)
            for name in ("WIKI_IT_URL", "WIKI_IT_USER", "WIKI_IT_PASSWORD")
        }
        missing = [name for name, value in settings.items() if not value]
        if missing:
            raise ShikiUserMessage(
                f"wiki_it の接続設定がありません。{', '.join(missing)} を設定してください。"
            )

        try:
            _wiki_it_client = WikiIt(
                url=settings["WIKI_IT_URL"],
                user=settings["WIKI_IT_USER"],
                password=settings["WIKI_IT_PASSWORD"],
            )
        except (ProtocolError, OSError) as error:
            raise ShikiUserMessage(
                f"wiki_it に接続できませんでした ({error})。WIKI_IT_URL とサーバーの状態を確認してください。"
            ) from error
        except Fault as error:
            raise ShikiUserMessage(f"wiki_it がエラーを返しました: {error.faultString}") from error
        except Exception as error:  # WikiIt はログイン失敗を Exception("DokuWiki login failed") で知らせる
            raise ShikiUserMessage(
                "wiki_it にログインできませんでした。WIKI_IT_USER と WIKI_IT_PASSWORD を確認してください。"
            ) from error

    return _wiki_it_client


def _call_wiki_it(method: str, *args):
    """wiki_it を呼ぶ。認証や接続のエラーは ShikiUserMessage にする (ページ名の誤りなどは LLM に直させる)。"""
    try:
        return getattr(get_wiki_it(), method)(*args)
    except ProtocolError as error:
        if error.errcode in (401, 403):
            raise ShikiUserMessage(
                f"wiki_it に権限がありません (HTTP {error.errcode})。WIKI_IT_USER と WIKI_IT_PASSWORD を確認してください。"
            ) from error
        raise ShikiUserMessage(f"wiki_it に接続できませんでした (HTTP {error.errcode})。") from error
    except OSError as error:
        raise ShikiUserMessage(f"wiki_it に接続できませんでした ({error})。") from error


# ---------- Shiki 自身のツール (Coco には見せない) ----------

SHIKI_OWN_TOOL_LIST = [
    {
        "type": "function",
        "function": {
            "name": "search_shiki_knowledge",
            "description": (
                "Search Shiki's own knowledge notes (Windows, WSL, Claude, bookmarks and more) by keyword. "
                "Use this first, before searching wiki_it."
            ),
            "parameters": {
                "type": "object",
                "properties": {"keyword": {"type": "string"}},
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_wiki_it_page",
            "description": (
                "Get the full text of a known DokuWiki page from wiki_it. The returned page uses DokuWiki "
                "markup, not standard Markdown. Use this only after the page name is known."
            ),
            "parameters": {
                "type": "object",
                "properties": {"page": {"type": "string"}},
                "required": ["page"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_wiki_it_pages",
            "description": (
                "List available DokuWiki pages from wiki_it when you need to inspect candidates or namespace "
                "structure. These pages are DokuWiki pages, not Markdown documents."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_wiki_it",
            "description": (
                "Search wiki_it DokuWiki pages by keyword when the page name is not known yet. These pages use "
                "DokuWiki markup, not standard Markdown. After finding a candidate, call get_wiki_it_page to read it."
            ),
            "parameters": {
                "type": "object",
                "properties": {"keyword": {"type": "string"}},
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_wiki_it_bookmarks",
            "description": (
                "List the user's bookmarks: the wiki_it pages the user refers to often. "
                "Use this when the user asks for bookmarks."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    *SHIKI_AGENT_TOOL_LIST,
    LIST_SHIKI_TOOLS_TOOL_SPEC,
]

# Shiki 直属の agent。Coco の LLM 呼び出しには渡さないが、`/tools rachael <依頼>` で直接呼べる
SHIKI_AGENT_HANDLERS = {RACHAEL_NAME: lambda args: run_rachael(args.get("request") or "")}

# このツールの結果 (ブックマークの一覧) は、LLM に書き直させずにそのまま答えにする。
# 書き直させると、LocalAI が 500 を返したり中身のない文になったりした (実機で確認)
BOOKMARKS_TOOL_NAME = "list_wiki_it_bookmarks"

_wiki_it_helper = WikiItHelper()
_knowledge_reader = KnowledgeReader()

SHIKI_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in SHIKI_OWN_TOOL_LIST}


def _required(args: dict, name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    return value.strip()


SHIKI_OWN_TOOL_HANDLERS = {
    BOOKMARKS_TOOL_NAME: lambda args: _wiki_it_helper.list_bookmarks(),
    "search_shiki_knowledge": lambda args: _knowledge_reader.search(_required(args, "keyword")),
    "get_wiki_it_page": lambda args: _call_wiki_it("get_page", _required(args, "page")),
    "list_wiki_it_pages": lambda args: _call_wiki_it("list_pages"),
    "search_wiki_it": lambda args: _call_wiki_it("search", _required(args, "keyword")),
    LIST_SHIKI_TOOLS_NAME: lambda args: list_shiki_tools(SHIKI_OWN_TOOL_LIST, args.get("agent")),
}


def run_shiki_tool(tool_name: str, args: dict):
    """Shiki のツールを 1 つ実行する。エラーは LLM に返して直させるため、例外にせず dict で返す。"""
    handler = SHIKI_OWN_TOOL_HANDLERS.get(tool_name)
    if handler is None:
        allowed = ", ".join(sorted(SHIKI_OWN_TOOL_NAMES))
        return {"tool_name": tool_name, "error": f"Only these tools can be used: {allowed}"}
    try:
        return handler(args)
    except Exception as error:  # noqa: BLE001 - エラーは LLM に返して判断させる
        return {"tool_name": tool_name, "error": str(error), "error_type": error.__class__.__name__}


# ---------- Coco に見せるツール ----------

class ShikiAgent:
    name = "shiki"
    # 本文は configurations/ (SHIKI.md, rules/, knowledge/) から作る。Shiki の LLM 呼び出しにだけ渡す
    # 起動時に 1 回だけ読むので、/knowledge shiki にはそのとき読んだファイルを見せる
    _sections = load_sections()
    system_prompt = build_system_prompt(_sections)
    knowledge_files = tuple(path for path, _ in _sections)

    tool_spec = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Ask Shiki about the wiki_it DokuWiki: Shiki searches and reads wiki_it pages and answers. "
                "Shiki also answers about AI Agent Systems through its agent Rachael. "
                "Read-only: Shiki cannot create or edit pages."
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


SHIKI_AGENT_TOOL = ShikiAgent.tool_spec
SHIKI_AGENT_TOOL_NAME = ShikiAgent.name


def list_knowledge_files() -> list[Path]:
    """Shiki が system prompt に入れたファイル (起動時に読んだもの)。/knowledge shiki が使う。"""
    return list(ShikiAgent.knowledge_files)


# ---------- LocalAI の呼び出し ----------

def call_llm(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """messages を送り、アシスタントのメッセージ (content と tool_calls) を返す。失敗したら RuntimeError。"""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    # 名前などの値はプレースホルダにして送り、応答で戻す (LLM に書き写させると化けるため)
    masker = Masker(messages)
    payload = {
        "model": os.environ.get("SHIKI_MODEL") or DEFAULT_MODEL,
        "messages": masker.mask_messages(messages),
    }
    if tools:
        payload["tools"] = tools
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Shiki LLM request failed: {error}") from error
    if not isinstance(message, dict):
        raise RuntimeError("Shiki LLM request failed: message is not an object")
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
    if name not in SHIKI_OWN_TOOL_NAMES or set(data) - {"name", "parameters", "arguments", "type"}:
        return message
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except ValueError:
            return message
    if not isinstance(arguments, dict):
        return message
    logger.info("Recovered a Shiki tool call written as text: %s", name)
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
    # wiki_it (XML-RPC) は DateTime を返すことがあるので default=str
    text = json.dumps(result, ensure_ascii=False, default=str)
    return text if len(text) <= TOOL_RESULT_CHAR_LIMIT else text[:TOOL_RESULT_CHAR_LIMIT] + "…"


def _response(answer: str, results: list) -> dict:
    """Coco にそのまま返す形。"""
    return {
        "tool": SHIKI_AGENT_TOOL_NAME,
        "tool_result": results[-1] if results else None,
        "tool_results": results,
        "answer": answer,
    }


def _ask_rachael(request: str, results: list) -> dict:
    """Rachael に依頼文をそのまま渡し、答えをまとめ直さずに返す。

    Shiki の LLM が tool_calls の request に書いた文は使わない (書き写すときに日本語が崩れることがあるため)。
    """
    try:
        result = run_rachael(request)
    except (RuntimeError, ValueError) as error:
        results.append({"tool_name": RACHAEL_NAME, "error": str(error)})
        return _response(str(error), results)
    results.append(result)
    return _response(result.get("answer") or "", results)


def run_shiki(request: str) -> dict:
    """shiki ツール: Shiki のプロンプトと Shiki のツールで ReAct を回し、wiki_it についての依頼に答える。"""
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request is required")

    messages = [
        {"role": "system", "content": ShikiAgent.system_prompt},
        {"role": "user", "content": request.strip()},
    ]
    results = []
    for step in range(MAX_SHIKI_TOOL_STEPS):
        # 最後の回はツールを渡さず、ここまでの結果で答えさせる
        step_tools = SHIKI_OWN_TOOL_LIST if step < MAX_SHIKI_TOOL_STEPS - 1 else None
        try:
            message = call_llm(messages, tools=step_tools)
        except RuntimeError as error:
            return _response(str(error), results)
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            return _response((message.get("content") or "").strip(), results)

        tool_call = tool_calls[0]
        tool_name = tool_call.get("function", {}).get("name", "")
        if tool_name == RACHAEL_NAME:
            return _ask_rachael(request.strip(), results)
        try:
            args = json.loads(tool_call.get("function", {}).get("arguments") or "{}")
        except ValueError as error:
            result = {"tool_name": tool_name, "error": f"Tool arguments are not valid JSON: {error}"}
        else:
            result = run_shiki_tool(tool_name, args if isinstance(args, dict) else {})
        results.append(result)
        if isinstance(result, dict) and result.get("error_type") == ShikiUserMessage.__name__:
            # 設定・ログイン・接続のエラーは再試行しても直らない。LLM に書かせると「成功した」などと
            # 誤って伝えることがあった (実機で確認) ので、エラーの文をそのまま答えにする
            return _response(result["error"], results)
        if tool_name == BOOKMARKS_TOOL_NAME and isinstance(result, str):
            return _response(result, results)
        if tool_name == LIST_SHIKI_TOOLS_NAME and isinstance(result, list):
            # 一覧はコードが作るので、LLM に書き直させずにそのまま返す。Chat UI はカードにする
            # (Rachael は agent_cards、ツールは tool_cards)
            agent = args.get("agent") if isinstance(args, dict) else None
            return {**_response(format_shiki_tools(result, agent), results), **tool_cards(result)}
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
