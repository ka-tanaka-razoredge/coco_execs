"""list_shiki_tools: Shiki のツールの一覧を返す Shiki のツール。

Kyoko の list_kyoko_tools と同じ。聞かれたかどうかの判断は LLM、一覧の中身はコードが作る。
一覧は {name, description} なので、そのまま Chat UI のカード (tool_cards) にもなる。
これがないと、LLM は「list」という語から list_wiki_it_pages を呼び、wiki のページ一覧を返していた (実機で確認)。
"""

LIST_SHIKI_TOOLS_NAME = "list_shiki_tools"

LIST_SHIKI_TOOLS_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": LIST_SHIKI_TOOLS_NAME,
        "description": (
            "Return the list of Shiki's tools and what each one does. "
            "Call this whenever the user asks what tools or abilities Shiki has, "
            "and answer from the returned list. Do not call other tools to find this out."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}


def list_shiki_tools(tool_list: list[dict]) -> list[dict]:
    """Shiki のツール (tool_list) の、ツール名と説明の一覧。list_shiki_tools 自身は入れない。"""
    return [
        {"name": tool["function"]["name"], "description": tool["function"].get("description", "")}
        for tool in tool_list
        if tool["function"]["name"] != LIST_SHIKI_TOOLS_NAME
    ]


def format_shiki_tools(tools: list[dict]) -> str:
    """list_shiki_tools の結果を、そのままユーザーに返せる箇条書きにする。"""
    title = "Shiki のツール:"
    if not tools:
        return f"{title} なし"
    return title + "\n" + "\n".join(f"- {tool['name']}: {tool['description']}" for tool in tools)
