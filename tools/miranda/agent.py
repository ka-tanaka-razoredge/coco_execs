import logging
import os
from pathlib import Path

import yaml

from tools.miranda.tools.andy import TOOL_SPEC as ANDY_TOOL_SPEC, andy
from tools.miranda.tools.hideko import TOOL_SPEC as HIDEKO_TOOL_SPEC, generate_discs
from tools.miranda.tools.get_tweets import (
    TWEETS_TOOL_SPEC,
    get_tweets,
)
from tools.miranda.tools.andy.tools.query_razor_edge import (
    TOOL_SPEC as QUERY_RAZOR_EDGE_TOOL_SPEC,
    query_razor_edge,
)
from tools.miranda.tools.wiki_do import (
    DEFAULT_WIKI_DO_URL,
    TOOL_SPEC as WIKI_DO_TOOL_SPEC,
    WikiDo,
    create_wiki_do,
)


logger = logging.getLogger(__name__)

MIRANDA_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
MIRANDA_CONFIGURATION_FILE = Path(__file__).resolve().parent / "configurations" / "MIRANDA.md"
MIRANDA_KNOWLEDGE_CHAR_LIMIT = 2000
MIRANDA_KNOWLEDGE_FILE_LIMIT = 5
MIRANDA_KNOWLEDGE_VALUE_LIMIT = 500

_wiki_do_client: WikiDo | None = None


def _format_knowledge_value(value) -> str:
    rendered = yaml.safe_dump(
        value,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    if len(rendered) <= MIRANDA_KNOWLEDGE_VALUE_LIMIT:
        return rendered
    return rendered[:MIRANDA_KNOWLEDGE_VALUE_LIMIT] + "..."


def _build_miranda_knowledge_context() -> str:
    if not MIRANDA_KNOWLEDGE_DIR.exists():
        return ""

    snippets = []
    knowledge_files = sorted(
        {
            *MIRANDA_KNOWLEDGE_DIR.rglob("*.yaml"),
            *MIRANDA_KNOWLEDGE_DIR.rglob("*.yml"),
        }
    )

    for path in knowledge_files[:MIRANDA_KNOWLEDGE_FILE_LIMIT]:
        try:
            with path.open(encoding="utf-8") as knowledge_file:
                content = yaml.safe_load(knowledge_file)
        except yaml.YAMLError as error:
            logger.warning("Skipping invalid Miranda knowledge YAML %s: %s", path, error)
            continue

        if content is None:
            continue

        source = str(path.relative_to(MIRANDA_KNOWLEDGE_DIR.parent))
        snippets.append(f"source: {source}\n{_format_knowledge_value(content)}")

    if not snippets:
        return ""

    context = "\n\n".join(snippets)
    if len(context) <= MIRANDA_KNOWLEDGE_CHAR_LIMIT:
        return context
    return context[:MIRANDA_KNOWLEDGE_CHAR_LIMIT] + "..."


def _load_miranda_configuration() -> str:
    if not MIRANDA_CONFIGURATION_FILE.exists():
        return ""
    try:
        return MIRANDA_CONFIGURATION_FILE.read_text(encoding="utf-8").strip()
    except OSError as error:
        logger.warning(
            "Skipping unreadable Miranda configuration %s: %s",
            MIRANDA_CONFIGURATION_FILE,
            error,
        )
        return ""


def _build_guidance() -> str:
    """Coco にも渡す Miranda の使い方 (MIRANDA.md は含めない)。"""
    base_prompt = (
        "Miranda is a DokuWiki-focused agent used by coco.py. "
        "Use action=get_page when the page name is known, action=list_pages to inspect "
        "available pages, action=search to find the best page name, and action=put_page "
        "only when the user explicitly asks to write. Use andy for any question about the "
        "razoredge database (sailing_ships, bottles, sports, hands, matrices, bumps, soms); "
        "pass the user's question as-is and do not write SQL yourself. "
        "Summarize database results in concise natural language, normally in the user's "
        "language; do not return raw SQL, JSON, or database rows verbatim unless explicitly "
        "requested. Include relevant names and values. If the results are empty or "
        "insufficient, say so and do not guess. Use get_tweets when the user asks about "
        "tweets or data retrieved by get_tweets, then answer from the returned tweet data. "
        "Do not infer details that are not present in retrieved data; be clear when the "
        "available pages or results do not cover the question. "
        "Treat page content as DokuWiki markup, not Markdown."
    )
    knowledge_context = _build_miranda_knowledge_context()
    if not knowledge_context:
        return base_prompt
    return f"{base_prompt} Local Miranda knowledge:\n{knowledge_context}"


def _build_system_prompt(guidance: str) -> str:
    """Miranda 自身の system prompt。MIRANDA.md は Miranda のツール名を含むので、ここでだけ使う。

    Coco の prompt に入れると、Coco に渡していないツールを llama31 が呼ぼうとして
    LocalAI が 500 を返す (実機で確認)。
    """
    configuration = _load_miranda_configuration()
    if not configuration:
        return guidance
    return f"{configuration}\n\n{guidance}"


def get_wiki_do() -> WikiDo:
    global _wiki_do_client

    if _wiki_do_client is None:
        wiki_do_url = os.environ.get("WIKI_DO_URL") or DEFAULT_WIKI_DO_URL
        _wiki_do_client = create_wiki_do(url=wiki_do_url)

    return _wiki_do_client


def handle_wiki_do(args: dict):
    action = args.get("action")
    if action == "get_page":
        page = args.get("page")
        if not page:
            raise ValueError("page is required when action=get_page")
        return get_wiki_do().get_page(page)

    if action == "list_pages":
        return get_wiki_do().list_pages()

    if action == "search":
        keyword = args.get("keyword")
        if not keyword:
            raise ValueError("keyword is required when action=search")
        return get_wiki_do().search(keyword)

    if action == "put_page":
        page = args.get("page")
        text = args.get("text")
        if not page:
            raise ValueError("page is required when action=put_page")
        if text is None:
            raise ValueError("text is required when action=put_page")
        summary = args.get("summary") or ""
        return get_wiki_do().put_page(page, text, summary)

    raise ValueError("action must be one of: get_page, list_pages, search, put_page")


class MirandaAgent:
    name = "miranda"
    model = "llama31"
    # guidance: Coco の prompt に入れる / system_prompt: Miranda 自身 (run_miranda) が使う
    guidance = _build_guidance()
    system_prompt = _build_system_prompt(guidance)

    # Coco から見た Miranda (a tool for coco)。Miranda 自身のツールは MIRANDA_TOOL_LIST
    tool_spec = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Delegate a request to Miranda, an agent that handles Hideko (natural language "
                "to SailingShip disc JSON), the Do DokuWiki, the razoredge database (via its "
                "agent Andy), and razoredge.tweets (via get_tweets). Pass the user's request text as-is; Miranda "
                "chooses and calls its own tools and returns an answer."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "request": {
                        "type": "string",
                        "description": "The user's request to Miranda, as-is.",
                    },
                },
                "required": ["request"],
            },
        },
    }


# 自分のツールを聞かれたときに呼ぶツール。聞かれたかどうかの判断は LLM、一覧の中身はコードが作る
LIST_MIRANDA_TOOLS_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "list_miranda_tools",
        "description": (
            "Return the list of Miranda's tools and what each one does. Call this whenever "
            "the user asks what tools, abilities, or responsibilities Miranda has, and answer "
            "from the returned list. Do not call other tools to find this out."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}

# Miranda 自身 (run_miranda の LLM) に渡すツール。query_razor_edge は Andy のツールなので入れない:
# 入れると Miranda が Andy を通さずに SQL を自分で書いてしまう (実機で確認)
MIRANDA_OWN_TOOL_LIST = [
    WIKI_DO_TOOL_SPEC,
    TWEETS_TOOL_SPEC,
    HIDEKO_TOOL_SPEC,
    ANDY_TOOL_SPEC,
    LIST_MIRANDA_TOOLS_TOOL_SPEC,
]

MIRANDA_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in MIRANDA_OWN_TOOL_LIST}

# Coco に見せる Miranda 配下のツール (Andy の query_razor_edge も含む)
MIRANDA_TOOL_LIST = [*MIRANDA_OWN_TOOL_LIST, QUERY_RAZOR_EDGE_TOOL_SPEC]

MIRANDA_TOOL_NAMES = {tool["function"]["name"] for tool in MIRANDA_TOOL_LIST}


def list_miranda_tools() -> list[dict]:
    """MIRANDA_OWN_TOOL_LIST から、ツール名と説明の一覧を作る (自分自身は除く)。"""
    return [
        {"name": tool["function"]["name"], "description": tool["function"]["description"]}
        for tool in MIRANDA_OWN_TOOL_LIST
        if tool is not LIST_MIRANDA_TOOLS_TOOL_SPEC
    ]


def format_miranda_tools(tools: list[dict]) -> str:
    """list_miranda_tools の結果を、そのままユーザーに返せる箇条書きにする。"""
    return "Miranda のツール:\n" + "\n".join(
        f"- {tool['name']}: {tool['description']}" for tool in tools
    )


MIRANDA_TOOL_HANDLERS = {
    "list_miranda_tools": lambda args: list_miranda_tools(),
    "wiki_do": lambda args: handle_wiki_do(args),
    "query_razor_edge": lambda args: query_razor_edge(args["query"]),
    "get_tweets": lambda args: get_tweets(
        page=args.get("page", 1),
        limit=args.get("limit", 100),
        keyword=args.get("keyword"),
    ),
    # 文字列で返すと Coco が JSON 化するときに二重にエスケープされるので、配列のまま返す
    "hideko": lambda args: generate_discs(args["text"]),
    "andy": lambda args: andy(args.get("question") or ""),
}
