"""shiki: wiki_it (DokuWiki) の使い手。

Miranda が wiki_do を扱うのと同じ形で、wiki_it を読み取り専用で扱う。
接続先と認証は環境変数 WIKI_IT_URL / WIKI_IT_USER / WIKI_IT_PASSWORD を使う。
"""

import os

from tools.shiki.helpers.configuration_loader import build_system_prompt
from tools.shiki.tools.wiki_it import WikiIt


MAX_SHIKI_TOOL_STEPS = 10

_wiki_it_client: WikiIt | None = None


def get_wiki_it() -> WikiIt:
    global _wiki_it_client

    if _wiki_it_client is None:
        settings = {
            name: os.environ.get(name)
            for name in ("WIKI_IT_URL", "WIKI_IT_USER", "WIKI_IT_PASSWORD")
        }
        missing = [name for name, value in settings.items() if not value]
        if missing:
            raise RuntimeError(f"{', '.join(missing)} must be set")

        _wiki_it_client = WikiIt(
            url=settings["WIKI_IT_URL"],
            user=settings["WIKI_IT_USER"],
            password=settings["WIKI_IT_PASSWORD"],
        )

    return _wiki_it_client


def handle_wiki_it(args: dict):
    action = args.get("action")
    if action == "get_page":
        page = args.get("page")
        if not page:
            raise ValueError("page is required when action=get_page")
        return get_wiki_it().get_page(page)

    if action == "list_pages":
        return get_wiki_it().list_pages()

    if action == "search":
        keyword = args.get("keyword")
        if not keyword:
            raise ValueError("keyword is required when action=search")
        return get_wiki_it().search(keyword)

    # wiki_it は書き込み (put_page) を提供していない
    raise ValueError("action must be one of: get_page, list_pages, search")


class ShikiAgent:
    name = "shiki"
    # 本文は configurations/ (SHIKI.md, rules/, knowledge/) から作る
    system_prompt = build_system_prompt()

    tool_spec = {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Shiki: read-only access to the wiki_it DokuWiki. Page content uses DokuWiki "
                "markup, not standard Markdown. If the page name is not known, call "
                "action=search first and then call action=get_page for the best candidate. "
                "Writing is not supported."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["get_page", "list_pages", "search"],
                    },
                    "page": {"type": "string"},
                    "keyword": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    }


SHIKI_TOOL_LIST = [
    ShikiAgent.tool_spec,
]

SHIKI_TOOL_NAMES = {tool["function"]["name"] for tool in SHIKI_TOOL_LIST}

SHIKI_TOOL_HANDLERS = {
    "shiki": lambda args: handle_wiki_it(args),
}
