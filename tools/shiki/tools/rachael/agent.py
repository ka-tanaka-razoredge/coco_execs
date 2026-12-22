"""Rachael: Shiki の agent。AI Agent System についての知見の担当。

wiki_it の ai_agent.index と、そのページに張られたリンク先 (1 段だけ)、そこに貼られたメディアを読んで答える。
読んでよい範囲は RACHAEL.md に書く (コードでは制限しない)。
流れ: configurations/RACHAEL.md と configurations/knowledge/ を読む → まず knowledge をキーワードで探す
→ 節が当たったら、ツールを渡さずにその節から LLM に答えさせる (1 回だけ)
→ 当たらなければ LLM がツールを呼ぶ (最大 MAX_STEPS 回) → LLM が結果から答える。
knowledge を先に探すのは、ツールを渡すと llama31 は knowledge で答えられるときも wiki_it を読みに行き、
wiki やほかの節の文で答えたため (「AgentをAgentたらしめているのは?」で実機で確認)。
ツールが失敗したら、エラーを結果として LLM に見せて直させる。
接続・認証のエラーは直らないので、LLM を呼ばずにそのまま答えにする。
"""

import json
import logging
import os
from pathlib import Path

import requests

from llm_masking import Masker
from tools.shiki.tools.knowledge_reader import BODY_POINTS, HEADING_POINTS, KnowledgeReader, _keys
from tools.shiki.tools.rachael.tools.wiki_it_reader import (
    GET_WIKI_IT_ATTACHMENT_TOOL_SPEC,
    GET_WIKI_IT_PAGE_TOOL_SPEC,
    RachaelUserMessage,
    handle_get_attachment,
    handle_get_page,
)


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent / "configurations"
CONFIGURATION_FILE = CONFIGURATIONS_DIR / "RACHAEL.md"
KNOWLEDGE_DIR = CONFIGURATIONS_DIR / "knowledge"
# Zone.Identifier などの付属ファイルを読まないよう、拡張子で絞る
KNOWLEDGE_SUFFIXES = {".md", ".yaml", ".yml"}

DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
DEFAULT_MAX_TOKENS = 1000
REQUEST_TIMEOUT_SECONDS = 120
# ツールを呼べる回数。最後の回はツールを渡さず、答えを書かせる
# (ai_agent.index を読み、リンク先やメディアをいくつか読めるだけの回数)
MAX_STEPS = 6
# LLM に見せるツール結果の上限 (文字数)
RESULT_CHAR_LIMIT = 8000

# Rachael の LLM 呼び出し (run_rachael()) に渡すツール
RACHAEL_OWN_TOOL_LIST = [GET_WIKI_IT_PAGE_TOOL_SPEC, GET_WIKI_IT_ATTACHMENT_TOOL_SPEC]
RACHAEL_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in RACHAEL_OWN_TOOL_LIST}
RACHAEL_OWN_TOOL_HANDLERS = {
    GET_WIKI_IT_PAGE_TOOL_SPEC["function"]["name"]: handle_get_page,
    GET_WIKI_IT_ATTACHMENT_TOOL_SPEC["function"]["name"]: handle_get_attachment,
}

TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "rachael",
        "description": (
            "Ask Rachael, the agent under Shiki in charge of knowledge about AI Agent Systems "
            "(AI agents, agent hosts, LLM clients and providers, agent instructions and configuration). "
            "Rachael reads the wiki_it page ai_agent.index and the pages linked from it. "
            "Pass the user's request as-is."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "request": {
                    "type": "string",
                    "description": "The user's request about AI Agent Systems, as-is.",
                }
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
        logger.warning("Skipping unreadable Rachael configuration %s: %s", CONFIGURATION_FILE, error)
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
            logger.warning("Skipping unreadable Rachael knowledge %s: %s", path, error)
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


# Shiki の knowledge 検索 (見出しで節に分け、キーワードで当てる) を Rachael の knowledge で使う
_knowledge_reader = KnowledgeReader(KNOWLEDGE_DIR)


# 当たったとみなす節の点の下限。点の付け方は Shiki の KnowledgeReader.search と同じ
# (語ごとに、見出しに含まれれば HEADING_POINTS、本文だけなら BODY_POINTS)。
# 「AI Agent の Actors は?」が見出しの「Agent」だけ (3 点) で仕様の節に当たり、wiki を読まずに間違えた (実機で確認)
MIN_KNOWLEDGE_POINTS = 5
# LLM に見せる行の数の上限。節を丸ごと見せると、llama31 は近くの文をつないで答えた (実機で確認)
MAX_KNOWLEDGE_LINES = 3


def _section_points(section: dict, keys: set[str]) -> int:
    heading = section["heading"].lower()
    body = section["text"].lower()
    return sum(HEADING_POINTS if key in heading else BODY_POINTS if key in body else 0 for key in keys)


def _line_points(line: str, keys: set[str]) -> int:
    line = line.lower()
    return sum(1 for key in keys if key in line)


def search_knowledge(request: str) -> str | None:
    """依頼文で knowledge を探し、当たった行を見出しの経路つきで返す。当たらなければ None。

    1. 点がいちばん高い節を選ぶ (MIN_KNOWLEDGE_POINTS に届かなければ当たりなし)。
    2. その節の行に、依頼文の語がいくつ含まれるかで点を付け、1 位の点の行だけを返す (最大 MAX_KNOWLEDGE_LINES 行)。
    """
    keys = _keys(request)
    scored = [(_section_points(section, keys), section) for section in _knowledge_reader.sections()]
    if not scored:
        return None
    points, section = max(scored, key=lambda item: item[0])  # 同じ点なら先の節
    if points < MIN_KNOWLEDGE_POINTS:
        return None
    lines = [(_line_points(line, keys), line.strip()) for line in section["text"].splitlines() if line.strip()]
    top = max(line_points for line_points, _ in lines)
    if top == 0:
        return None
    hits = [line for line_points, line in lines if line_points == top][:MAX_KNOWLEDGE_LINES]
    return f"## {section['heading']} ({section['file']})\n" + "\n".join(hits)


def knowledge_system_prompt(hits: str) -> str:
    """knowledge で当たった行を system prompt の末尾に足す (ツールを渡さない 1 回の LLM 呼び出しで使う)。

    user のメッセージに添えると、Masker が「…」の中をプレースホルダにして、答えの肝心な部分が
    LLM に見えなくなった (実機で確認)。Masker は system を変えないので system に入れる。
    """
    return (
        f"{build_system_prompt()}\n\n## 知識から見つかった行\n"
        f"質問にはこの行をもとに答える。この行の文は書き換えずに引く。\n\n{hits}"
    )


# ---------- ツール ----------

def run_tool(name: str, args: dict):
    """ツールを実行する。失敗は例外にせず {"error": ...} で返す (LLM に見せて直させるため)。"""
    handler = RACHAEL_OWN_TOOL_HANDLERS.get(name)
    if handler is None:
        available = ", ".join(sorted(RACHAEL_OWN_TOOL_NAMES))
        return {"tool_name": name, "error": f"unknown tool: {name} (use one of: {available})"}
    try:
        return handler(args)
    except Exception as error:  # noqa: BLE001 - エラーは LLM に返して判断させる
        logger.info("Rachael tool %s failed: %s", name, error)
        return {"tool_name": name, "error": str(error), "error_type": error.__class__.__name__}


def _dump(value) -> str:
    # wiki_it (XML-RPC) は DateTime を返すことがあるので default=str
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= RESULT_CHAR_LIMIT else text[:RESULT_CHAR_LIMIT] + "…"


# ---------- LocalAI の呼び出し ----------

def call_llm(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """messages を送り、アシスタントのメッセージ (content と tool_calls) を返す。失敗したら RuntimeError。"""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    # 名前などの値はプレースホルダにして送り、応答で戻す (LLM に書き写させると化けるため)
    masker = Masker(messages)
    payload = {
        "model": os.environ.get("RACHAEL_MODEL") or DEFAULT_MODEL,
        "messages": masker.mask_messages(messages),
        "temperature": 0.1,
        "max_tokens": int(os.environ.get("RACHAEL_MAX_TOKENS") or DEFAULT_MAX_TOKENS),
    }
    if tools:
        payload["tools"] = tools
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Rachael LLM request failed: {error}") from error
    if not isinstance(message, dict):
        raise RuntimeError("Rachael LLM request failed: message is not an object")
    return masker.unmask_message(message)


# ---------- ReAct ----------

def _response(answer: str, results: list) -> dict:
    return {"answer": answer, "tool_results": results}


def run_rachael(request: str) -> dict:
    """rachael ツール: wiki_it の ai_agent.index とそのリンク先を読み、AI Agent System についての依頼に答える。"""
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request is required")

    hits = search_knowledge(request.strip())
    if hits is not None:
        messages = [
            {"role": "system", "content": knowledge_system_prompt(hits)},
            {"role": "user", "content": request.strip()},
        ]
        try:
            message = call_llm(messages, tools=None)
        except RuntimeError as error:
            return _response(str(error), [hits])
        return _response((message.get("content") or "").strip(), [hits])

    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": request.strip()},
    ]
    results = []
    for step in range(MAX_STEPS):
        # 最後の回はツールを渡さず、ここまでの結果で答えさせる
        step_tools = RACHAEL_OWN_TOOL_LIST if step < MAX_STEPS - 1 else None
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
            result = run_tool(tool_name, args if isinstance(args, dict) else {})
        results.append(result)
        if isinstance(result, dict) and result.get("error_type") == RachaelUserMessage.__name__:
            # 設定・ログイン・接続のエラーは再試行しても直らないので、エラーの文をそのまま答えにする
            return _response(result["error"], results)
        messages += [
            {"role": "assistant", "content": message.get("content") or "", "tool_calls": [tool_call]},
            {
                "role": "tool",
                "tool_call_id": tool_call.get("id") or f"call_{step}",
                "content": _dump(result),
            },
        ]

    # ここには来ない (最後の回はツールを渡していない) が、tool_calls を返されたときのため
    return _response("", results)
