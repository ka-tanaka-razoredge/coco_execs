"""Yukari: Miranda の agent。get_tweets (razoredge.[tweets, tweet_relations]) と wiki_do (DokuWiki Do) の担当。

流れ: configurations/YUKARI.md と configurations/knowledge/ を読む → LLM が get_tweets / wiki_do /
search_knowledge_on_demand (configurations/knowledge_on_demand/ の検索。実例集の写しなど。tools/rag.py) を
呼ぶ (最大 MAX_STEPS 回。wiki_do の search → get_page のように続けて呼べる) → LLM が結果から答える。
ツールが失敗したら、エラーを結果として LLM に見せて直させる。
"""

import json
import logging
import os
import re
from pathlib import Path

import requests

from llm_masking import Masker

from .tools.rag import NOT_FOUND, SEARCH_KNOWLEDGE_ON_DEMAND_TOOL_SPEC, search_knowledge_on_demand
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
# LLM に見せるツール結果の上限 (文字数)。1 件ごとではなく、1 回の依頼で呼んだ全ツールの結果の合計
# (結果は messages にたまっていくため)。llama31 の context_size 16384 トークンから、プロンプトと応答の分を引いた目安
TOTAL_RESULT_CHAR_LIMIT = 12000
# 最後のツール結果の末尾に添える指示。YUKARI.md や依頼文に書くだけでは、長いページ本文のあとで
# llama31 が従わず、英語の依頼に英語で答える (実機で確認)
ANSWER_LANGUAGE_REMINDER = "\n\n[答えは必ず日本語で書く]"

# Yukari の LLM 呼び出し (yukari()) に渡すツール
YUKARI_OWN_TOOL_LIST = [TWEETS_TOOL_SPEC, WIKI_DO_TOOL_SPEC, SEARCH_KNOWLEDGE_ON_DEMAND_TOOL_SPEC]
YUKARI_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in YUKARI_OWN_TOOL_LIST}
# tools で絞るとき、指定されたツールと一緒に渡すツール。search_knowledge_on_demand は Wiki (wiki_do) の写しを探すので、
# `/tools yukari #wiki_do ...` でも使えるようにする
TOOLS_USED_WITH = {"wiki_do": ("search_knowledge_on_demand",)}
# 依頼文にこれらの語があれば、LLM を呼ぶ前に search_knowledge_on_demand を実行し、結果をツールの結果として会話に入れる。
# ツール説明や YUKARI.md に「実例は search_knowledge_on_demand で」と書いても、llama31 は Sport や Form の依頼で
# wiki_do を選んだ (実機で確認)。system prompt に足す形も効かなかったので、ツールの結果の形で渡す
CATALOG_REQUEST_PATTERN = re.compile(r"catalog|実例|例|見繕|選", re.IGNORECASE)
# 依頼文から検索語を作るとき外すもの: 符帳 (#wiki_do など) と、用語集が添えた言い換え (「（見繕う: …）」)
_TOOL_MARK_PATTERN = re.compile(r"#[A-Za-z_][A-Za-z0-9_]*")
_GLOSSARY_NOTE_PATTERN = re.compile(r"（[^（）]*?: [^（）]*）")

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

_KANA_PATTERN = re.compile(r"[ぁ-ゖァ-ヺ]")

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
        if name == "search_knowledge_on_demand":
            return search_knowledge_on_demand(args.get("keyword"))
        raise ValueError(f"unknown tool: {name} (use one of: {', '.join(sorted(YUKARI_OWN_TOOL_NAMES))})")
    except Exception as error:  # noqa: BLE001 - エラーは LLM に返して判断させる
        logger.info("Yukari tool %s failed: %s", name, error)
        return {"error": str(error)}


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _longest_prefix(size: int, render, limit: int) -> str | None:
    """render(n) が limit 文字に収まる最大の n (1 <= n < size) を探し、その文字列を返す。なければ None。"""
    low, high, best = 1, size - 1, None
    while low <= high:
        middle = (low + high) // 2
        text = render(middle)
        if len(text) <= limit:
            best, low = text, middle + 1
        else:
            high = middle - 1
    return best


def render_result(result, limit: int) -> str:
    """ツール結果を limit 文字以内の文字列にする。

    収まらないときは、リスト (または dict の中のいちばん長いリスト) を件の単位で切り、
    全体の件数と表示した件数を先頭に書く。リストがなければ文字の単位で切り、文字数を書く。
    """
    text = _dump(result)
    if len(text) <= limit:
        return text

    key, items = None, result
    if isinstance(result, dict):
        lists = [name for name, value in result.items() if isinstance(value, list)]
        key = max(lists, key=lambda name: len(_dump(result[name])), default=None)
        items = result.get(key) if lists else None
    if isinstance(items, list):

        def render_items(count: int) -> str:
            shown = items[:count] if key is None else {**result, key: items[:count]}
            return (
                f"[長いため一部を省略: この結果は全 {len(items)} 件。以下は先頭 {count} 件だけ。"
                f"件数は {len(items)} 件として答え、省略があることも伝える]\n{_dump(shown)}"
            )

        rendered = _longest_prefix(len(items), render_items, limit)
        if rendered is not None:
            return rendered

    # wiki のページなどの長い文字列や、1 件だけで limit を超えるリスト
    body = result if isinstance(result, str) else text

    def render_text(count: int) -> str:
        return (
            f"[長いため一部を省略: この結果は全 {len(body)} 文字。以下は先頭 {count} 文字だけ。"
            f"続きがあることも伝える]\n{_dump(body[:count]) if body is result else body[:count]}"
        )

    return _longest_prefix(len(body), render_text, limit) or text[:limit]


def render_results(results: list, total_limit: int) -> list[str]:
    """全ツール結果を、合計 total_limit 文字以内の文字列にする。

    上限を等分し、短い結果が使わなかった分は長い結果に回す (search の短い結果のあとの get_page など)。
    """
    lengths = [len(_dump(result)) for result in results]
    rendered = [""] * len(results)
    remaining = total_limit
    shortest_first = sorted(range(len(results)), key=lengths.__getitem__)
    for done, index in enumerate(shortest_first):
        rendered[index] = render_result(results[index], remaining // (len(results) - done))
        remaining -= len(rendered[index])
    return rendered


# ---------- LocalAI の呼び出し ----------

class LLMServerError(RuntimeError):
    """LocalAI が 5xx を返した。ツールを渡した呼び出しでは、ツールなしで呼び直す (Redmine #574)。"""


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
        status_code = getattr(response, "status_code", None)
        if isinstance(status_code, int) and status_code >= 500:
            raise LLMServerError(f"Yukari LLM request failed: {response.status_code} {response.text[:200]}")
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


def ensure_japanese(answer: str) -> str:
    """答えにかながなければ (指示しても英語で答えることがある)、LLM に和訳させる。訳せなければ元の答えを返す。"""
    if not answer or _KANA_PATTERN.search(answer):
        return answer
    try:
        message = call_llm(
            [
                {
                    "role": "system",
                    "content": "ユーザーの文章を日本語に訳し、訳文だけを返す。固有名詞、ページ名、コードは原文のまま残す。",
                },
                {"role": "user", "content": answer},
            ]
        )
    except RuntimeError as error:
        logger.warning("Yukari could not translate the answer: %s", error)
        return answer
    translated = (message.get("content") or "").strip()
    return translated if _KANA_PATTERN.search(translated) else answer


def catalog_search_keyword(request: str) -> str | None:
    """依頼文が実例集の依頼 (CATALOG_REQUEST_PATTERN) なら、search_knowledge_on_demand に渡す検索語を返す。違えば None。

    検索語は依頼文そのものから、符帳と用語集の言い換えを除いたもの (語の重み付けは rag.retrieve が行う)。
    """
    if not CATALOG_REQUEST_PATTERN.search(request):
        return None
    keyword = _GLOSSARY_NOTE_PATTERN.sub("", _TOOL_MARK_PATTERN.sub("", request)).strip()
    return keyword or None


def prefetch_catalogs(request: str, own_tool_names: set[str]) -> dict | None:
    """実例集の依頼なら search_knowledge_on_demand を先に実行し、tool_results の 1 件を返す。見つからなければ None。"""
    if "search_knowledge_on_demand" not in own_tool_names:
        return None
    keyword = catalog_search_keyword(request)
    if keyword is None:
        return None
    result = run_tool("search_knowledge_on_demand", {"keyword": keyword})
    if not isinstance(result, str) or result == NOT_FOUND:
        # 見つからない・失敗したときは入れない (LLM には wiki_do などで探させる)
        return None
    # prefetched: LLM ではなくコードが呼んだ印
    return {"tool": "search_knowledge_on_demand", "arguments": {"keyword": keyword}, "result": result, "prefetched": True}


_BRACE_TABLE = str.maketrans({"{": "｛", "}": "｝"})


def soften_braces(result):
    """文字列の結果 (Wiki の本文、実例集の写しの検索結果) の波かっこを全角にする。それ以外はそのまま返す。

    Wiki の本文の `{there: [G2, G1]}` のような波かっこを、ツールを渡した呼び出しで LLM に見せると、
    LocalAI が 500 を返した (Redmine #574。llama31 が崩れた JSON を出力するためと見ている)。
    tweets などの JSON の結果は構造として波かっこを含み、問題なく動いているので変えない。
    """
    return result.translate(_BRACE_TABLE) if isinstance(result, str) else result


def _fill_tool_messages(messages: list[dict], tool_results: list[dict]) -> None:
    """messages の tool メッセージに、全ツール結果を合計 TOTAL_RESULT_CHAR_LIMIT 文字以内で入れる。

    結果が増えると 1 件あたりの割り当てが減るので、前の結果も入れ直す。最後の結果には日本語で答える指示を添える。
    """
    tool_messages = [message for message in messages if message["role"] == "tool"]
    contents = render_results(
        [soften_braces(entry["result"]) for entry in tool_results],
        TOTAL_RESULT_CHAR_LIMIT - len(ANSWER_LANGUAGE_REMINDER),
    )
    contents[-1] += ANSWER_LANGUAGE_REMINDER
    for tool_message, content in zip(tool_messages, contents):
        tool_message["content"] = content


# ---------- 公開関数 ----------

def yukari(request: str, tools: list[str] | None = None) -> dict:
    """tweets や DokuWiki Do についての依頼に答える。答えと、呼んだツールの結果 (そのまま) を返す。

    tools を渡すと (/tools の符帳 `#wiki_do` などで指定されたとき)、LLM に渡すツールをそれだけに絞る。
    ただし wiki_do には、その写しを探す search_knowledge_on_demand も付ける (TOOLS_USED_WITH)。
    """
    if not isinstance(request, str) or not request.strip():
        raise ValueError("request is required")
    own_tools = YUKARI_OWN_TOOL_LIST
    if tools:
        allowed = set(tools)
        for name in tools:
            allowed.update(TOOLS_USED_WITH.get(name, ()))
        own_tools = [tool for tool in YUKARI_OWN_TOOL_LIST if tool["function"]["name"] in allowed]
        if not own_tools:
            raise ValueError(f"tools must be some of: {', '.join(sorted(YUKARI_OWN_TOOL_NAMES))}")
    own_tool_names = {tool["function"]["name"] for tool in own_tools}

    messages = [
        {"role": "system", "content": build_system_prompt()},
        {"role": "user", "content": request.strip()},
    ]
    tool_results = []
    prefetched = prefetch_catalogs(request.strip(), own_tool_names)
    if prefetched is not None:
        # LLM が search_knowledge_on_demand を呼んだのと同じ形で会話に入れる (LLM が呼べる回数は減らさない)
        tool_results.append(prefetched)
        messages += [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_prefetch",
                        "type": "function",
                        "function": {
                            "name": "search_knowledge_on_demand",
                            "arguments": json.dumps(prefetched["arguments"], ensure_ascii=False),
                        },
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_prefetch", "content": ""},
        ]
        _fill_tool_messages(messages, tool_results)
    for step in range(MAX_STEPS):
        # 最後の回はツールを渡さず、ここまでの結果で答えさせる
        step_tools = own_tools if step < MAX_STEPS - 1 else None
        try:
            message = call_llm(messages, tools=step_tools)
        except LLMServerError as error:
            if not step_tools:
                raise
            # ツールを渡すと LocalAI が 500 を返すことがある (Redmine #574)。ツールなしなら通るので、
            # ここまでの結果で答えさせる
            logger.warning("Yukari LLM failed with tools; answering without tools: %s", error)
            message = call_llm(messages, tools=None)
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            answer = ensure_japanese((message.get("content") or "").strip())
            return {"answer": answer, "tool_results": tool_results}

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
                "content": "",  # 下でまとめて入れる
            },
        ]
        _fill_tool_messages(messages, tool_results)

    # ここには来ない (最後の回はツールを渡していない) が、tool_calls を返されたときのため
    return {"answer": "", "tool_results": tool_results}

