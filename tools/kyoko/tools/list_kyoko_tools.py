"""list_kyoko_tools: Kyoko (または配下の agent) のツールの一覧を返す Kyoko のツール。

Miranda の list_miranda_tools と同じ。聞かれたかどうか・誰のツールかの判断は LLM、一覧の中身はコードが作る。
一覧は {name, description} なので、そのまま Chat UI のカードにもなる。
"""

from tools.kyoko.tools.nabiki.agent import NABIKI_OWN_TOOL_LIST, TOOL_SPEC as NABIKI_TOOL_SPEC
from tools.kyoko.tools.query_real_map import QUERY_REAL_MAP_TOOL_SPEC

KYOKO_NAME = "kyoko"
NABIKI_NAME = NABIKI_TOOL_SPEC["function"]["name"]
LIST_TOOLS_AGENTS = (KYOKO_NAME, NABIKI_NAME)

# Kyoko 直属の agent。一覧のカードでは agent_cards に出す
KYOKO_AGENT_TOOL_LIST = [NABIKI_TOOL_SPEC]
KYOKO_AGENT_NAMES = {tool["function"]["name"] for tool in KYOKO_AGENT_TOOL_LIST}

LIST_KYOKO_TOOLS_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "list_kyoko_tools",
        "description": (
            "Return the list of tools and agents and what each one does, for Kyoko or her agent nabiki. "
            "Call this whenever the user asks what tools, abilities, or responsibilities Kyoko or Nabiki has, "
            "and answer from the returned list. Do not call other tools to find this out."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "agent": {
                    "type": "string",
                    "enum": list(LIST_TOOLS_AGENTS),
                    "description": "Whose tools to list. Use nabiki when the user names Nabiki; otherwise kyoko (the default).",
                }
            },
        },
    },
}

# list_kyoko_tools(agent) が一覧にするツール (list_kyoko_tools 自身は入れない)
_TOOLS_BY_AGENT = {
    KYOKO_NAME: [QUERY_REAL_MAP_TOOL_SPEC, *KYOKO_AGENT_TOOL_LIST],
    NABIKI_NAME: list(NABIKI_OWN_TOOL_LIST),
}


def _normalize_agent(agent: str | None) -> str:
    name = (agent or KYOKO_NAME).strip().lower()
    if name not in _TOOLS_BY_AGENT:
        raise ValueError(f"agent must be one of: {', '.join(LIST_TOOLS_AGENTS)}")
    return name


def list_kyoko_tools(agent: str | None = None) -> list[dict]:
    """Kyoko (既定) か配下の agent (nabiki) の、ツール名と説明の一覧を作る。"""
    return [
        {"name": tool["function"]["name"], "description": tool["function"]["description"]}
        for tool in _TOOLS_BY_AGENT[_normalize_agent(agent)]
    ]


def format_kyoko_tools(tools: list[dict], agent: str | None = None) -> str:
    """list_kyoko_tools の結果を、そのままユーザーに返せる箇条書きにする。"""
    title = f"{_normalize_agent(agent).capitalize()} のツール:"
    if not tools:
        return f"{title} なし"
    return title + "\n" + "\n".join(f"- {tool['name']}: {tool['description']}" for tool in tools)


def tool_cards(tools: list[dict]) -> dict:
    """一覧を Chat UI のカードの段に分ける。配下の agent (Nabiki) は agent_cards、ツールは tool_cards。空の段は付けない。"""
    groups = {
        "agent_cards": [tool for tool in tools if tool["name"] in KYOKO_AGENT_NAMES],
        "tool_cards": [tool for tool in tools if tool["name"] not in KYOKO_AGENT_NAMES],
    }
    return {key: cards for key, cards in groups.items() if cards}
