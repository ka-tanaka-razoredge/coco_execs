"""Yukari: Miranda の agent。get_tweets (razoredge.[tweets, tweet_relations]) と wiki_do (DokuWiki Do) の担当。

流れ: configurations/YUKARI.md と configurations/knowledge/ を読む → LLM が get_tweets / wiki_do を
呼ぶ (最大 MAX_STEPS 回。wiki_do の search → get_page のように続けて呼べる) → LLM が結果から答える。
ツールが失敗したら、エラーを結果として LLM に見せて直させる。
"""

import json
import logging
import os
from pathlib import Path

import requests

from llm_masking import Masker

from .tools.get_tweets import TWEETS_TOOL_SPEC, get_tweets
from .tools.wiki_do import DEFAULT_WIKI_DO_URL, TOOL_SPEC as WIKI_DO_TOOL_SPEC, WikiDo, create_wiki_do


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent / "configurations"
CONFIGURATION_FILE = CONFIGURATIONS_DIR / "YUKARI.md"
KNOWLEDGE_DIR = CONFIGURATIONS_DIR / "knowledge"
# Zone.Identifier などの付属ファイルを読まないよう、拡張子で絞る
KNOWLEDGE_SUFFIXES = {".md", ".yaml", ".yml"}

DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
DEFAULT_MAX_TOKENS = 1000
REQUEST_TIMEOUT_SECONDS = 120
# ツールを呼べる回数。最後の回はツールを渡さず、答えを書かせる
MAX_STEPS = 4
# LLM に見せるツール結果の上限 (文字数)。tweets は 100 件で大きくなる
RESULT_CHAR_LIMIT = 6000

# Yukari の LLM 呼び出し (yukari()) に渡すツール
YUKARI_OWN_TOOL_LIST = [TWEETS_TOOL_SPEC, WIKI_DO_TOOL_SPEC]
YUKARI_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in YUKARI_OWN_TOOL_LIST}

TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "yukari",
        "description": (
            "Ask Yukari, the agent in charge of tweets (razoredge.[tweets, tweet_relations]) and the Do DokuWiki, "
            "in natural language. Yukari fetches tweets or wiki pages and answers from them. "
            "Pass the user's request as-is; do not call get_tweets or wiki_do yourself."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "request": {
                    "type": "string",
                    "description": "The user's request about tweets or the Do DokuWiki, as-is.",
                }
            },
            "required": ["request"],
        },
    },
}

_wiki_do_client: WikiDo | None = None


# ---------- プロンプト ----------

def _load_configuration() -> str:
    try:
        return CONFIGURATION_FILE.read_text(encoding="utf-8").strip()
    except OSError as error:
        logger.warning("Skipping unreadable Yukari configuration %s: %s", CONFIGURATION_FILE, error)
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
            logger.warning("Skipping unreadable Yukari knowledge %s: %s", path, error)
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


# ---------- ツール ----------

def get_wiki_do() -> WikiDo:
    global _wiki_do_client
    if _wiki_do_client is None:
        _wiki_do_client = create_wiki_do(url=os.environ.get("WIKI_DO_URL") or DEFAULT_WIKI_DO_URL)
    return _wiki_do_client


def handle_wiki_do(args: dict):
    action = args.get("action")
    if action == "get_page":
        if not args.get("page"):
            raise ValueError("page is required when action=get_page")
        text = get_wiki_do().get_page(args["page"])
        if not text or not str(text).strip():
            # DokuWiki はないページに空文字を返す。空のまま LLM に返すと LocalAI が 500 を返したり、
            # LLM が中身のない答えを書いたりする (実機で確認) ので、エラーにして search を促す
            raise ValueError(
                f"page '{args['page']}' not found. Page names are lowercase ids such as "
                "'hand.index'; use action=search with a keyword to find the page name, "
                "then action=get_page with that id."
            )
        return text
    if action == "list_pages":
        return get_wiki_do().list_pages()
    if action == "search":
        if not args.get("keyword"):
            raise ValueError("keyword is required when action=search")
        return get_wiki_do().search(args["keyword"])
    if action == "put_page":
        if not args.get("page"):
            raise ValueError("page is required when action=put_page")
        if args.get("text") is None:
            raise ValueError("text is required when action=put_page")
        return get_wiki_do().put_page(args["page"], args["text"], args.get("summary") or "")
    raise ValueError("action must be one of: get_page, list_pages, search, put_page")


def run_tool(name: str, args: dict):
    """ツールを実行する。失敗は例外にせず {"error": ...} で返す (LLM に見せて直させるため)。"""
    try:
        if name == "get_tweets":
            return get_tweets(
                page=args.get("page", 1),
                limit=args.get("limit", 100),
                keyword=args.get("keyword"),
            )
        if name == "wiki_do":
            return handle_wiki_do(args)
        raise ValueError(f"unknown tool: {name} (use one of: {', '.join(sorted(YUKARI_OWN_TOOL_NAMES))})")
    except Exception as error:  # noqa: BLE001 - エラーは LLM に返して判断させる
        logger.info("Yukari tool %s failed: %s", name, error)
        return {"error": str(error)}


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


# ---------- LocalAI の呼び出し ----------

def call_llm(messages: list[dict], tools: list[dict] | None = None) -> dict:
    """messages を送り、アシスタントのメッセージ (content と tool_calls) を返す。失敗したら RuntimeError。"""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    # 名前などの値はプレースホルダにして送り、応答で戻す (LLM に書き写させると化けるため)
    masker = Masker(messages)
    payload = {
        "model": os.environ.get("YUKARI_MODEL") or DEFAULT_MODEL,
        "messages": masker.mask_messages(messages),
        "temperature": 0.1,
        "max_tokens": int(os.environ.get("YUKARI_MAX_TOKENS") or DEFAULT_MAX_TOKENS),
    }
    if tools:
        payload["tools"] = tools
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Yukari LLM request failed: {error}") from error
    if not isinstance(message, dict):
        raise RuntimeError("Yukari LLM request failed: message is not an object")
    return masker.unmask_message(message)


def _parse_arguments(tool_call: dict) -> dict:
    try:
        args = json.loads(tool_call.get("function", {}).get("arguments") or "{}")
    except ValueError:
        return {}
    return args if isinstance(args, dict) else {}


# ---------- 公開関数 ----------

def yukari(request: str, tools: list[str] | None = None) -> dict:
    """tweets や DokuWiki Do についての依頼に答える。答えと、呼んだツールの結果 (そのまま) を返す。

    tools を渡すと (/tools の符帳 `#wiki_do` などで指定されたとき)、LLM に渡すツールをそれだけに絞る。
    """
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request is required")
    own_tools = YUKARI_OWN_TOOL_LIST
    if tools:
        own_tools = [tool for tool in YUKARI_OWN_TOOL_LIST if tool["function"]["name"] in tools]
        if not own_tools:
            raise ValueError(f"tools must be some of: {', '.join(sorted(YUKARI_OWN_TOOL_NAMES))}")
    own_tool_names = {tool["function"]["name"] for tool in own_tools}

    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": request.strip()},
    ]
    tool_results = []
    for step in range(MAX_STEPS):
        # 最後の回はツールを渡さず、ここまでの結果で答えさせる
        step_tools = own_tools if step < MAX_STEPS - 1 else None
        message = call_llm(messages, tools=step_tools)
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            return {"answer": (message.get("content") or "").strip(), "tool_results": tool_results}

        tool_call = tool_calls[0]
        name = tool_call.get("function", {}).get("name", "")
        args = _parse_arguments(tool_call)
        if name in YUKARI_OWN_TOOL_NAMES and name not in own_tool_names:
            # tools で絞ったのに渡していないツールを呼ばれたときは実行せず、エラーを見せて直させる
            result = {"error": f"only these tools may be used: {', '.join(sorted(own_tool_names))}"}
        else:
            result = run_tool(name, args)
        tool_results.append({"tool": name, "arguments": args, "result": result})
        messages += [
            {"role": "assistant", "content": message.get("content") or "", "tool_calls": [tool_call]},
            {
                "role": "tool",
                "tool_call_id": tool_call.get("id") or f"call_{step}",
                "content": _truncate(_dump(result), RESULT_CHAR_LIMIT),
            },
        ]

    # ここには来ない (最後の回はツールを渡していない) が、tool_calls を返されたときのため
    return {"answer": "", "tool_results": tool_results}

