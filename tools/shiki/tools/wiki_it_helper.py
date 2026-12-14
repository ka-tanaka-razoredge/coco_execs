"""wiki_it に接続せずに答えられるもの (ブックマークなど) を扱う。"""

from pathlib import Path

from tools.shiki.helpers.configuration_loader import KNOWLEDGE_DIR


DEFAULT_BOOKMARKS_FILE = KNOWLEDGE_DIR / "bookmarks.md"


class WikiItHelper:
    def __init__(self, bookmarks_file: Path = DEFAULT_BOOKMARKS_FILE):
        self.bookmarks_file = bookmarks_file

    def list_bookmarks(self) -> str:
        """bookmarks.md の箇条書き (`- ` で始まる行) を、そのまま答えにできる文にする。"""
        items = [
            line.strip()
            for line in self.bookmarks_file.read_text(encoding="utf-8").splitlines()
            if line.strip().startswith("- ")
        ]
        if not items:
            return "ブックマークはありません。"
        return "ブックマーク:\n" + "\n".join(items)
