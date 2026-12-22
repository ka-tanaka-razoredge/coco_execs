"""Rachael が wiki_it を読むツール (get_wiki_it_page, get_wiki_it_attachment)。読み取り専用。

接続先と認証は Shiki と同じ環境変数 WIKI_IT_URL / WIKI_IT_USER / WIKI_IT_PASSWORD。
Shiki の get_wiki_it() は使わない (Shiki の agent.py が Rachael を import するので、逆向きに import すると循環する)。
読んでよいページ (ai_agent.index と、そこからリンクされたページ) は RACHAEL.md に書く。コードでは制限しない (ユーザーの決定)。
"""

import os
from html.parser import HTMLParser
from pathlib import PurePosixPath
from xmlrpc.client import Fault, ProtocolError

from tools.shiki.tools.wiki_it import WikiIt

GET_WIKI_IT_PAGE_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "get_wiki_it_page",
        "description": (
            "Get the full text of a wiki_it DokuWiki page. Start with ai_agent.index; after that, read only "
            "pages linked from ai_agent.index. The page uses DokuWiki markup, not standard Markdown."
        ),
        "parameters": {
            "type": "object",
            "properties": {"page": {"type": "string", "description": "Page id, e.g. ai_agent.index"}},
            "required": ["page"],
        },
    },
}

GET_WIKI_IT_ATTACHMENT_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "get_wiki_it_attachment",
        "description": (
            "Get the text of a media file embedded in a wiki_it page as {{...}}, e.g. coco_web_search.html "
            "from {{ :coco_web_search.html |}}. Text files only (HTML is returned as plain text); images cannot be read."
        ),
        "parameters": {
            "type": "object",
            "properties": {"media": {"type": "string", "description": "Media id, e.g. coco_web_search.html"}},
            "required": ["media"],
        },
    },
}

# 文字として読めるメディア。画像などのバイナリは LLM (llama31) が読めないのでエラーにする
TEXT_MEDIA_SUFFIXES = {".html", ".htm", ".txt", ".md", ".csv", ".json", ".xml", ".yaml", ".yml"}
HTML_SUFFIXES = {".html", ".htm"}

_client: WikiIt | None = None


class RachaelUserMessage(Exception):
    """LLM に再試行させても直らないエラー (設定・ログイン・接続)。LLM を呼ばず、この文をそのまま答えにする。"""


def get_wiki_it() -> WikiIt:
    global _client

    if _client is None:
        settings = {name: os.environ.get(name) for name in ("WIKI_IT_URL", "WIKI_IT_USER", "WIKI_IT_PASSWORD")}
        missing = [name for name, value in settings.items() if not value]
        if missing:
            raise RachaelUserMessage(f"wiki_it の接続設定がありません。{', '.join(missing)} を設定してください。")
        try:
            _client = WikiIt(
                url=settings["WIKI_IT_URL"],
                user=settings["WIKI_IT_USER"],
                password=settings["WIKI_IT_PASSWORD"],
            )
        except (ProtocolError, OSError) as error:
            raise RachaelUserMessage(
                f"wiki_it に接続できませんでした ({error})。WIKI_IT_URL とサーバーの状態を確認してください。"
            ) from error
        except Fault as error:
            raise RachaelUserMessage(f"wiki_it がエラーを返しました: {error.faultString}") from error
        except Exception as error:  # WikiIt はログイン失敗を Exception("DokuWiki login failed") で知らせる
            raise RachaelUserMessage(
                "wiki_it にログインできませんでした。WIKI_IT_USER と WIKI_IT_PASSWORD を確認してください。"
            ) from error
    return _client


def _call_wiki_it(method: str, *args):
    """wiki_it を呼ぶ。認証や接続のエラーは RachaelUserMessage にする (ページ名の誤りなどは LLM に直させる)。"""
    try:
        return getattr(get_wiki_it(), method)(*args)
    except ProtocolError as error:
        if error.errcode in (401, 403):
            raise RachaelUserMessage(
                f"wiki_it に権限がありません (HTTP {error.errcode})。WIKI_IT_USER と WIKI_IT_PASSWORD を確認してください。"
            ) from error
        raise RachaelUserMessage(f"wiki_it に接続できませんでした (HTTP {error.errcode})。") from error
    except OSError as error:
        raise RachaelUserMessage(f"wiki_it に接続できませんでした ({error})。") from error


def _required(args: dict, name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is required")
    return value.strip()


def handle_get_page(args: dict) -> str:
    page = _required(args, "page")
    text = _call_wiki_it("get_page", page)
    if not text:
        # DokuWiki はないページに "" を返す。空の結果を LLM に渡すと LocalAI が 500 を返した (Yukari で確認)
        raise ValueError(f"page not found: {page}")
    return text


def normalize_media_id(media: str) -> str:
    """{{ :coco_web_search.html |}} や :coco_web_search.html?200 を coco_web_search.html にする。"""
    media = media.strip().strip("{}").strip()
    media = media.split("|", 1)[0].split("?", 1)[0].strip()
    return media.lstrip(":")


class _HtmlText(HTMLParser):
    """HTML から本文の文字だけを取る (script と style は捨てる)。"""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def html_to_text(html: str) -> str:
    parser = _HtmlText()
    parser.feed(html)
    return "\n".join(parser.parts)


def handle_get_attachment(args: dict) -> str:
    media = normalize_media_id(_required(args, "media"))
    suffix = PurePosixPath(media).suffix.lower()
    if suffix not in TEXT_MEDIA_SUFFIXES:
        raise ValueError(f"{media} is not a text file; images and other binary files cannot be read")
    text = _call_wiki_it("get_attachment", media).decode("utf-8", errors="replace")
    return html_to_text(text) if suffix in HTML_SUFFIXES else text
