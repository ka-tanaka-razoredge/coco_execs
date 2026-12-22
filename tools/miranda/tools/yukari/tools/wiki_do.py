import os
from base64 import b64encode
from xmlrpc.client import ServerProxy, Transport

from .rag import RAG_PAGES


DEFAULT_WIKI_DO_URL = "https://razor-edge.net/study/do/dokuwiki_observee/lib/exe/xmlrpc.php"

TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "wiki_do",
        "description": (
            "Access DokuWiki via wiki_do. All page content uses DokuWiki markup, not standard "
            "Markdown. If the page name is not known, call action=search first and then "
            "action=get_page for the best candidate. Use put_page only when the user explicitly "
            "asks to write, and write DokuWiki markup. Supported actions: get_page, list_pages, "
            "search, put_page. "
            # llama31 は `#wiki_do` を付けた依頼で、写しのある実例集も wiki_do で読もうとする。YUKARI.md に
            # 書くより、ここに書くほうが効いた (Hand の依頼で search_do_catalogs を選んだのが 1/3 回 → 3/3 回。実機で確認)
            "The catalog pages (" + ", ".join(RAG_PAGES) + ") are copied to search_do_catalogs: "
            "for examples (実例) or requests to choose or pick from a catalog (選ぶ, 見繕う), "
            "use search_do_catalogs instead of wiki_do."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["get_page", "list_pages", "search", "put_page"],
                },
                "page": {"type": "string"},
                "keyword": {"type": "string"},
                "text": {
                    "type": "string",
                    "description": (
                        "DokuWiki markup text to write. Do not use standard Markdown unless "
                        "it is also valid DokuWiki syntax."
                    ),
                },
                "summary": {"type": "string"},
            },
            "required": ["action"],
        },
    },
}


class BasicAuthTransport(Transport):
    def __init__(self, user: str, password: str):
        super().__init__()
        credentials = f"{user}:{password}".encode("utf-8")
        self.authorization = f"Basic {b64encode(credentials).decode('ascii')}"

    def send_headers(self, connection, headers):
        super().send_headers(connection, headers)
        connection.putheader("Authorization", self.authorization)


class WikiDo:
    def __init__(self, url: str, user: str, password: str):
        if not url:
            raise ValueError("url must not be empty")
        if not user:
            raise ValueError("user must not be empty")
        if not password:
            raise ValueError("password must not be empty")

        self.url = url
        self.user = user
        self.password = password
        self.server = ServerProxy(
            url,
            transport=BasicAuthTransport(user, password),
            allow_none=True,
        )

        if not self.server.dokuwiki.login(user, password):
            raise RuntimeError("DokuWiki login failed")

    def get_page(self, page: str) -> str:
        if not page:
            raise ValueError("page must not be empty")
        return self.server.wiki.getPage(page)

    def put_page(self, page: str, text: str, summary: str = "") -> bool:
        if not page:
            raise ValueError("page must not be empty")
        if text is None:
            raise ValueError("text must not be None")
        options = {"sum": summary} if summary else {}
        return bool(self.server.wiki.putPage(page, text, options))

    def list_pages(self) -> list:
        return self.server.wiki.getAllPages()

    def search(self, keyword: str) -> list:
        if not keyword:
            raise ValueError("keyword must not be empty")
        return self.server.dokuwiki.search(keyword)


def create_wiki_do(
    url: str = DEFAULT_WIKI_DO_URL,
    user: str | None = None,
    password: str | None = None,
) -> WikiDo:
    resolved_user = user or os.environ.get("WIKI_DO_USER")
    resolved_password = password or os.environ.get("WIKI_DO_PASSWORD")

    if not resolved_user or not resolved_password:
        raise RuntimeError("Set WIKI_DO_USER/WIKI_DO_PASSWORD")

    return WikiDo(url=url, user=resolved_user, password=resolved_password)
