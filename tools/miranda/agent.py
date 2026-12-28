import logging
import re
from pathlib import Path

import yaml

from tools.miranda.tools.andy import TOOL_SPEC as ANDY_TOOL_SPEC, andy
from tools.miranda.tools.hideko import TOOL_SPEC as HIDEKO_TOOL_SPEC, generate_discs
from tools.miranda.tools.hideko.tools import GENERATE_DISCS_TOOL_SPEC
from tools.miranda.tools.andy.tools.query_razor_edge import (
    TOOL_SPEC as QUERY_RAZOR_EDGE_TOOL_SPEC,
    query_razor_edge,
)
from tools.miranda.tools.yukari import TOOL_SPEC as YUKARI_TOOL_SPEC, yukari
from tools.miranda.tools.yukari.agent import handle_wiki_do
from tools.miranda.tools.yukari.tools.get_tweets import TWEETS_TOOL_SPEC, get_tweets
from tools.miranda.tools.yukari.tools.rag import SEARCH_KNOWLEDGE_ON_DEMAND_TOOL_SPEC, search_knowledge_on_demand
from tools.miranda.tools.yukari.tools.wiki_do import TOOL_SPEC as WIKI_DO_TOOL_SPEC


logger = logging.getLogger(__name__)

MIRANDA_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "configurations" / "knowledge"
MIRANDA_CONFIGURATION_FILE = Path(__file__).resolve().parent / "configurations" / "MIRANDA.md"
MIRANDA_KNOWLEDGE_CHAR_LIMIT = 2000
MIRANDA_KNOWLEDGE_FILE_LIMIT = 5
MIRANDA_KNOWLEDGE_VALUE_LIMIT = 500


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
    """Coco の prompt に入れる Miranda の使い方。

    Coco が持つのは miranda ツールだけなので、Miranda 配下の agent やツールの名前は書かない。
    書くと、Coco に渡していないツールを llama31 が呼ぼうとして LocalAI が 500 を返す (実機で確認)。
    """
    return (
        "Use the miranda tool for requests about Hideko (natural language to SailingShip disc JSON), "
        "the razoredge database (sailing_ships, bottles, sports, hands, matrices, bumps, soms), "
        "tweets, and the Do DokuWiki. Pass the user's request as-is in request; Miranda answers it."
    )


# Miranda 自身の答え方。Miranda が持つのは hideko / andy / yukari / list_miranda_tools だけなので、
# それ以外のツール名 (get_tweets, wiki_do, query_razor_edge) は書かない
MIRANDA_ANSWER_RULES = (
    "Use andy for any question about the razoredge database (sailing_ships, bottles, sports, hands, "
    "matrices, bumps, soms); pass the user's question as-is and do not write SQL yourself. "
    "Use yukari for requests that contain the word tweet (tweet, tweets, ツイート) or are about "
    "the Do DokuWiki; pass the user's request as-is. "
    "Summarize database results in concise natural language, normally in the user's "
    "language; do not return raw SQL, JSON, or database rows verbatim unless explicitly "
    "requested. Include relevant names and values. If the results are empty or "
    "insufficient, say so and do not guess. "
    "Do not infer details that are not present in retrieved data; be clear when the "
    "available pages or results do not cover the question. "
    "Treat page content as DokuWiki markup, not Markdown."
)


def _build_system_prompt() -> str:
    """Miranda 自身 (run_miranda) の system prompt: MIRANDA.md + 答え方 + Miranda の knowledge。"""
    parts = [_load_miranda_configuration(), MIRANDA_ANSWER_RULES]
    knowledge_context = _build_miranda_knowledge_context()
    if knowledge_context:
        parts.append(f"Local Miranda knowledge:\n{knowledge_context}")
    return "\n\n".join(part for part in parts if part)


class MirandaAgent:
    name = "miranda"
    model = "llama31"
    # guidance: Coco の prompt に入れる / system_prompt: Miranda 自身 (run_miranda) が使う
    guidance = _build_guidance()
    system_prompt = _build_system_prompt()

    # Coco から見た Miranda (a tool for coco)。Coco の LLM 呼び出しに渡す Miranda 関係のツールはこれだけ。
    # Miranda 自身のツールは MIRANDA_OWN_TOOL_LIST
    tool_spec = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Delegate a request to Miranda, an agent that handles Hideko (natural language "
                "to SailingShip disc JSON), the razoredge database except tweets (via its "
                "agent Andy), and tweets and the Do DokuWiki (via its agent Yukari). "
                "Pass the user's request text as-is; Miranda "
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


# 自分 (または配下の agent) のツールを聞かれたときに呼ぶツール。
# 聞かれたかどうか・誰のツールかの判断は LLM、一覧の中身はコードが作る
LIST_TOOLS_AGENTS = ("miranda", "hideko", "andy", "yukari")

LIST_MIRANDA_TOOLS_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "list_miranda_tools",
        "description": (
            "Return the list of tools and what each one does, for Miranda or one of her agents "
            "(hideko, andy, yukari). Call this whenever the user asks what tools, abilities, or "
            "responsibilities Miranda, Hideko, Andy, or Yukari has, and answer from the returned list. "
            "Do not call other tools to find this out."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "agent": {
                    "type": "string",
                    "enum": list(LIST_TOOLS_AGENTS),
                    "description": (
                        "Whose tools to list. Use hideko, andy or yukari when the user names that agent; "
                        "otherwise miranda (the default)."
                    ),
                }
            },
        },
    },
}

# Miranda 直属の agent (Hideko, Andy, Yukari) のツール定義。
# Coco の LLM 呼び出しには渡さない (Coco は miranda ツールだけを持つ)。/tools で agent を指定したときに使う
MIRANDA_AGENT_TOOL_LIST = [
    HIDEKO_TOOL_SPEC,
    ANDY_TOOL_SPEC,
    YUKARI_TOOL_SPEC,
]

# Miranda の LLM 呼び出し (run_miranda) に渡すツール。query_razor_edge は Andy のツールなので入れない:
# 入れると LLM が Andy を通さずに SQL を書いてしまう (実機で確認)。
# get_tweets と wiki_do も同じ理由で入れない (Yukari のツール)
MIRANDA_OWN_TOOL_LIST = [
    *MIRANDA_AGENT_TOOL_LIST,
    LIST_MIRANDA_TOOLS_TOOL_SPEC,
]

MIRANDA_OWN_TOOL_NAMES = {tool["function"]["name"] for tool in MIRANDA_OWN_TOOL_LIST}

# 答えの文まで返す agent。Miranda のプロンプトで LLM を呼んでまとめ直さず、答えをそのまま返す
# (実機で毎回 13〜15s かかっていた)。Hideko は disc の JSON を返すので入れない
MIRANDA_ANSWERING_AGENTS = {"andy", "yukari"}


# list_miranda_tools(agent) が一覧にするツール
_TOOLS_BY_AGENT = {
    "miranda": list(MIRANDA_AGENT_TOOL_LIST),
    "hideko": [GENERATE_DISCS_TOOL_SPEC],
    "andy": [QUERY_RAZOR_EDGE_TOOL_SPEC],
    "yukari": [TWEETS_TOOL_SPEC, WIKI_DO_TOOL_SPEC, SEARCH_KNOWLEDGE_ON_DEMAND_TOOL_SPEC],
}


def _normalize_agent(agent: str | None) -> str:
    name = (agent or "miranda").strip().lower()
    if name not in _TOOLS_BY_AGENT:
        raise ValueError(f"agent must be one of: {', '.join(LIST_TOOLS_AGENTS)}")
    return name


def list_miranda_tools(agent: str | None = None) -> list[dict]:
    """Miranda (既定) か配下の agent (andy, yukari) の、ツール名と説明の一覧を作る。"""
    return [
        {"name": tool["function"]["name"], "description": tool["function"]["description"]}
        for tool in _TOOLS_BY_AGENT[_normalize_agent(agent)]
    ]


# Miranda 直属の agent と、その agent に依頼文を渡すときの引数名
MIRANDA_AGENT_REQUEST_ARGS = {"hideko": "text", "andy": "question", "yukari": "request"}
MIRANDA_AGENT_NAMES = set(MIRANDA_AGENT_REQUEST_ARGS)


def _has_tool_mark(request: str, tool_name: str) -> bool:
    """依頼文に符帳 `#ツール名` があるか。`#get_tweets2` のように名前が続くものは別物とみなす。"""
    return re.search(rf"#{re.escape(tool_name)}(?![A-Za-z0-9_])", request) is not None


def marked_tools(agent: str, request: str) -> list[str]:
    """agent のツールのうち、依頼文に符帳 (`#ツール名`) があるもの。"""
    return [
        tool["function"]["name"]
        for tool in _TOOLS_BY_AGENT[agent]
        if _has_tool_mark(request, tool["function"]["name"])
    ]


def agents_marked_in_request(agents: list[str], request: str) -> list[str]:
    """/tools で指定された agent のうち、自分のツールの符帳 (`#ツール名`) が依頼文にあるもの。

    順番は /tools に書かれた順 (依頼文に出てくる順ではない)。
    """
    return [agent for agent in agents if marked_tools(agent, request)]


def format_miranda_tools(tools: list[dict], agent: str | None = None) -> str:
    """list_miranda_tools の結果を、そのままユーザーに返せる箇条書きにする。"""
    return f"{_normalize_agent(agent).capitalize()} のツール:\n" + "\n".join(
        f"- {tool['name']}: {tool['description']}" for tool in tools
    )


MIRANDA_TOOL_HANDLERS = {
    "list_miranda_tools": lambda args: list_miranda_tools(args.get("agent")),
    "query_razor_edge": lambda args: query_razor_edge(args["query"]),
    "wiki_do": lambda args: handle_wiki_do(args),
    "search_knowledge_on_demand": lambda args: search_knowledge_on_demand(args.get("keyword")),
    "get_tweets": lambda args: get_tweets(
        page=args.get("page", 1),
        limit=args.get("limit", 100),
        keyword=args.get("keyword"),
    ),
    # 文字列で返すと Coco が JSON 化するときに二重にエスケープされるので、配列のまま返す
    "hideko": lambda args: generate_discs(args["text"]),
    "generate_discs": lambda args: generate_discs(args.get("text")),
    "andy": lambda args: andy(args.get("question") or ""),
    # tools は /tools の符帳で指定されたツール (Routing のときだけ渡る。LLM からは渡らない)
    "yukari": lambda args: yukari(args.get("request") or "", tools=args.get("tools")),
}
