"""Kyoko agent: Database real_map (192.168.10.7:3306 の MySQL) と、配下の agent Nabiki (財務) の担当。

Coco が知っているのは `kyoko` ツール (KYOKO_AGENT_TOOL) と run_kyoko だけ。
ここで持つのはプロンプト、LocalAI の呼び出し、ReAct。ツールの中身は tools/ にある
(query_real_map.py, list_kyoko_tools.py, 配下の agent nabiki/)。real_map は読み取り専用。

流れ: configurations/KYOKO.md と configurations/knowledge/ を読む → LLM が query_real_map / nabiki / list_kyoko_tools を呼ぶ
(最大 MAX_KYOKO_TOOL_STEPS 回。最後の回はツールを渡さず答えさせる) → LLM が結果から答える。
- SQL の誤りは結果として LLM に見せて直させる
- 接続・認証のエラーは直らないので、LLM を呼ばずにそのまま答えにする
- nabiki を呼んだら、Nabiki の答えを Kyoko の LLM でまとめ直さずにそのまま返す
  (LLM に書き写させると日本語や URL が化けることがあるため。Miranda と Andy / Yukari の関係と同じ)
"""

import json
import logging
import os
from pathlib import Path

import requests

from llm_masking import Masker
from tools.kyoko.tools.list_kyoko_tools import (
    KYOKO_AGENT_TOOL_LIST,
    LIST_KYOKO_TOOLS_TOOL_SPEC,
    format_kyoko_tools,
    list_kyoko_tools,
    tool_cards,
)
from tools.kyoko.tools.nabiki.agent import TOOL_SPEC as NABIKI_TOOL_SPEC, run_nabiki
from tools.kyoko.tools.query_real_map import (
    QUERY_REAL_MAP_TOOL_SPEC,
    RealMapConnectionError,
    handle_query_real_map,
)


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent / "configurations"
CONFIGURATION_FILE = CONFIGURATIONS_DIR / "KYOKO.md"
KNOWLEDGE_DIR = CONFIGURATIONS_DIR / "knowledge"
# Zone.Identifier などの付属ファイルを読まないよう、拡張子で絞る
KNOWLEDGE_SUFFIXES = {".md", ".yaml", ".yml"}

DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
DEFAULT_MAX_TOKENS = 1000
REQUEST_TIMEOUT_SECONDS = 120
# ツールを呼べる回数。最後の回はツールを渡さず、答えを書かせる (SQL を 3 回まで直せる)
MAX_KYOKO_TOOL_STEPS = 4
# LLM に見せるツール結果の上限 (文字数)。real_map は最大 200 行返る
TOOL_RESULT_CHAR_LIMIT = 8000

KYOKO_AGENT_TOOL_NAME = "kyoko"
NABIKI_TOOL_NAME = NABIKI_TOOL_SPEC["function"]["name"]
LIST_KYOKO_TOOLS_NAME = LIST_KYOKO_TOOLS_TOOL_SPEC["function"]["name"]


# ---------- Kyoko 自身のツール (Coco には見せない。中身は tools/ にある) ----------

# Kyoko の LLM 呼び出し (run_kyoko) に渡すツール
KYOKO_OWN_TOOL_LIST = [QUERY_REAL_MAP_TOOL_SPEC, *KYOKO_AGENT_TOOL_LIST, LIST_KYOKO_TOOLS_TOOL_SPEC]
KYOKO_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in KYOKO_OWN_TOOL_LIST}

# 結果を LLM に見せて続けるツール。nabiki と list_kyoko_tools は答えをそのまま返すので、run_kyoko で扱う
KYOKO_OWN_TOOL_HANDLERS = {QUERY_REAL_MAP_TOOL_SPEC["function"]["name"]: handle_query_real_map}

# Kyoko 直属の agent。Coco の LLM 呼び出しには渡さないが、`/tools nabiki <依頼>` で直接呼べる
KYOKO_AGENT_HANDLERS = {NABIKI_TOOL_NAME: lambda args: run_nabiki(args.get("request") or "")}


def run_kyoko_tool(tool_name: str, args: dict):
    """Kyoko のツールを 1 回実行する。エラーは LLM に返して直させるため、例外にせず dict で返す。"""
    handler = KYOKO_OWN_TOOL_HANDLERS.get(tool_name)
    if handler is None:
        allowed = ", ".join(sorted(KYOKO_OWN_TOOL_NAMES))
        return {"tool_name": tool_name, "error": f"Only these tools can be used: {allowed}"}
    try:
        return handler(args)
    except Exception as error:  # noqa: BLE001 - エラーは LLM に返して判断させる
        return {"tool_name": tool_name, "error": str(error), "error_type": error.__class__.__name__}


def _tool_list_response(tool_call: dict) -> dict:
    """list_kyoko_tools の答え。一覧はコードが作るので、LLM に書き直させずにそのまま返す (呼び出しを 1 回減らす)。"""
    args = _parse_arguments(tool_call)
    try:
        tools = list_kyoko_tools(args.get("agent"))
    except ValueError as error:
        return _response(str(error), [{"tool_name": LIST_KYOKO_TOOLS_NAME, "error": str(error)}])
    return {**_response(format_kyoko_tools(tools, args.get("agent")), [tools]), **tool_cards(tools)}


def _parse_arguments(tool_call: dict) -> dict:
    try:
        args = json.loads(tool_call.get("function", {}).get("arguments") or "{}")
    except ValueError:
        return {}
    return args if isinstance(args, dict) else {}


# ---------- Coco に見せるツール ----------

KYOKO_AGENT_TOOL = {
    "type": "function",
    "function": {
        "name": KYOKO_AGENT_TOOL_NAME,
        "description": (
            "Ask Kyoko about the real_map database (components, atoms, tags, thumbnails and their parent/child "
            "relations) or about finance (e.g. the USDJPY order book). Kyoko writes read-only SQL, queries "
            "real_map and answers, or asks its finance agent. Read-only: Kyoko cannot change the database."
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


# ---------- プロンプト ----------

def _load_configuration() -> str:
    try:
        return CONFIGURATION_FILE.read_text(encoding="utf-8").strip()
    except OSError as error:
        logger.warning("Skipping unreadable Kyoko configuration %s: %s", CONFIGURATION_FILE, error)
        return ""


def load_knowledge() -> str:
    """knowledge/ のファイルを、ファイル名の順につなげて返す。"""
    if not KNOWLEDGE_DIR.is_dir():
        return ""
    sections = []
    for path in sorted(KNOWLEDGE_DIR.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in KNOWLEDGE_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError as error:
            logger.warning("Skipping unreadable Kyoko knowledge %s: %s", path, error)
            continue
        if text:
            sections.append(f"<!-- {path.relative_to(CONFIGURATIONS_DIR).as_posix()} -->\n{text}")
    return "\n\n".join(sections)


def build_system_prompt() -> str:
    prompt = _load_configuration()
    knowledge = load_knowledge()
    if knowledge:
        prompt += f"\n\n## 知識\n{knowledge}"
    return prompt


# ---------- LocalAI の呼び出し ----------

def call_llm(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """messages を送り、アシスタントのメッセージ (content と tool_calls) を返す。失敗したら RuntimeError。"""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    # 名前などの値はプレースホルダにして送り、応答で戻す (LLM に書き写させると化けるため)
    masker = Masker(messages)
    payload = {
        "model": os.environ.get("KYOKO_MODEL") or DEFAULT_MODEL,
        "messages": masker.mask_messages(messages),
        "temperature": 0.1,
        "max_tokens": int(os.environ.get("KYOKO_MAX_TOKENS") or DEFAULT_MAX_TOKENS),
    }
    if tools:
        payload["tools"] = tools
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Kyoko LLM request failed: {error}") from error
    if not isinstance(message, dict):
        raise RuntimeError("Kyoko LLM request failed: message is not an object")
    return masker.unmask_message(message)


# ---------- ReAct ----------

def _dump_result(result) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str)
    return text if len(text) <= TOOL_RESULT_CHAR_LIMIT else text[:TOOL_RESULT_CHAR_LIMIT] + "…"


def _response(answer: str, results: list) -> dict:
    """Coco にそのまま返す形。"""
    return {
        "tool": KYOKO_AGENT_TOOL_NAME,
        "tool_result": results[-1] if results else None,
        "tool_results": results,
        "answer": answer,
    }


def _ask_nabiki(request: str, results: list) -> dict:
    """Nabiki に依頼文をそのまま渡し、答えをまとめ直さずに返す。

    Kyoko の LLM が tool_calls の request に書いた文は使わない (書き写すときに日本語が崩れることがあるため)。
    """
    try:
        result = run_nabiki(request)
    except (RuntimeError, ValueError) as error:
        results.append({"tool_name": NABIKI_TOOL_NAME, "error": str(error)})
        return _response(str(error), results)
    results.append(result)
    return _response(result.get("answer") or "", results)


def run_kyoko(request: str) -> dict:
    """kyoko ツール。real_map を調べるか Nabiki に聞くかを Kyoko の LLM が決めて答える。"""
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request is required")
    request = request.strip()

    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": request},
    ]
    results = []
    for step in range(MAX_KYOKO_TOOL_STEPS):
        # 最後の回はツールを渡さず、ここまでの結果で答えさせる
        step_tools = KYOKO_OWN_TOOL_LIST if step < MAX_KYOKO_TOOL_STEPS - 1 else None
        try:
            message = call_llm(messages, tools=step_tools)
        except RuntimeError as error:
            return _response(str(error), results)
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            return _response((message.get("content") or "").strip(), results)

        tool_call = tool_calls[0]
        tool_name = tool_call.get("function", {}).get("name", "")
        if tool_name == NABIKI_TOOL_NAME:
            return _ask_nabiki(request, results)
        if tool_name == LIST_KYOKO_TOOLS_NAME:
            return _tool_list_response(tool_call)
        try:
            args = json.loads(tool_call.get("function", {}).get("arguments") or "{}")
        except ValueError as error:
            result = {"tool_name": tool_name, "error": f"Tool arguments are not valid JSON: {error}"}
        else:
            result = run_kyoko_tool(tool_name, args if isinstance(args, dict) else {})
        results.append(result)
        if isinstance(result, dict) and result.get("error_type") == RealMapConnectionError.__name__:
            # 接続・認証のエラーは再試行しても直らないので、エラーの文をそのまま答えにする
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
