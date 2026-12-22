"""list_shiki_tools: Shiki (または配下の agent Rachael) のツールの一覧を返す Shiki のツール。

Kyoko の list_kyoko_tools と同じ。聞かれたかどうか・誰のツールかの判断は LLM、一覧の中身はコードが作る。
一覧は {name, description} なので、そのまま Chat UI のカードにもなる (配下の agent は agent_cards、ツールは tool_cards)。
これがないと、LLM は「list」という語から list_wiki_it_pages を呼び、wiki のページ一覧を返していた (実機で確認)。
"""

from tools.shiki.tools.rachael.agent import RACHAEL_OWN_TOOL_LIST, TOOL_SPEC as RACHAEL_TOOL_SPEC

LIST_SHIKI_TOOLS_NAME = "list_shiki_tools"
SHIKI_NAME = "shiki"
RACHAEL_NAME = RACHAEL_TOOL_SPEC["function"]["name"]
LIST_TOOLS_AGENTS = (SHIKI_NAME, RACHAEL_NAME)

# Shiki 直属の agent。一覧のカードでは agent_cards に出す
SHIKI_AGENT_TOOL_LIST = [RACHAEL_TOOL_SPEC]
SHIKI_AGENT_NAMES = {tool["function"]["name"] for tool in SHIKI_AGENT_TOOL_LIST}

LIST_SHIKI_TOOLS_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": LIST_SHIKI_TOOLS_NAME,
        "description": (
            "Return the list of tools and agents and what each one does, for Shiki or its agent rachael. "
            "Call this only when the user explicitly asks what tools or abilities Shiki or Rachael has, "
            "and answer from the returned list. Do not call other tools to find this out. "
            "Never call this for questions about AI agents themselves (actors, hosts, instructions, configuration): "
            "ask rachael instead."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "agent": {
                    "type": "string",
                    "enum": list(LIST_TOOLS_AGENTS),
                    "description": "Whose tools to list. Use rachael when the user names Rachael; otherwise shiki (the default).",
                }
            },
        },
    },
}


def _normalize_agent(agent: str | None) -> str:
    name = (agent or SHIKI_NAME).strip().lower()
    if name not in LIST_TOOLS_AGENTS:
        raise ValueError(f"agent must be one of: {', '.join(LIST_TOOLS_AGENTS)}")
    return name


def list_shiki_tools(shiki_tool_list: list[dict], agent: str | None = None) -> list[dict]:
    """Shiki (既定。ツールは shiki_tool_list) か配下の agent (rachael) の、ツール名と説明の一覧。

    list_shiki_tools 自身は入れない。shiki_tool_list を引数にするのは、Shiki の agent.py を import すると循環するため。
    """
    tool_list = RACHAEL_OWN_TOOL_LIST if _normalize_agent(agent) == RACHAEL_NAME else shiki_tool_list
    return [
        {"name": tool["function"]["name"], "description": tool["function"].get("description", "")}
        for tool in tool_list
        if tool["function"]["name"] != LIST_SHIKI_TOOLS_NAME
    ]


def format_shiki_tools(tools: list[dict], agent: str | None = None) -> str:
    """list_shiki_tools の結果を、そのままユーザーに返せる箇条書きにする。"""
    title = f"{_normalize_agent(agent).capitalize()} のツール:"
    if not tools:
        return f"{title} なし"
    return title + "\n" + "\n".join(f"- {tool['name']}: {tool['description']}" for tool in tools)


def tool_cards(tools: list[dict]) -> dict:
    """一覧を Chat UI のカードの段に分ける。配下の agent (Rachael) は agent_cards、ツールは tool_cards。空の段は付けない。"""
    groups = {
        "agent_cards": [tool for tool in tools if tool["name"] in SHIKI_AGENT_NAMES],
        "tool_cards": [tool for tool in tools if tool["name"] not in SHIKI_AGENT_NAMES],
    }
    return {key: cards for key, cards in groups.items() if cards}
