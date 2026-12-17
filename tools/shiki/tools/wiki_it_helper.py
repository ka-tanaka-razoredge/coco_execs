"""wiki_it に接続せずに答えられるもの (ブックマークなど) を扱う。"""

from pathlib import Path

from tools.shiki.helpers.configuration_loader import KNOWLEDGE_DIR


DEFAULT_KNOWLEDGE_FILE = KNOWLEDGE_DIR / "shiki_00000100.md"
DEFAULT_BOOKMARKS_SECTION = "bookmarks on wiki_it"


class WikiItHelper:
    def __init__(
        self,
        knowledge_file: Path = DEFAULT_KNOWLEDGE_FILE,
        section: str = DEFAULT_BOOKMARKS_SECTION,
    ):
        self.knowledge_file = knowledge_file
        self.section = section

    def _section_lines(self) -> list[str]:
        """`# <section>` の行から、次の `# ` 見出しの手前 (またはファイルの終わり) までの行。

        `## ` の小見出しは節の中として扱う。コードブロック (```) の中の `# ` は見出しにしない。
        節がなければ空。
        """
        lines = []
        inside = False
        in_code = False
        for line in self.knowledge_file.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("```"):
                in_code = not in_code
            elif not in_code and line.startswith("# "):
                if inside:
                    break
                inside = line[2:].strip() == self.section
                continue
            if inside:
                lines.append(line)
        return lines

    def list_bookmarks(self) -> str:
        """ブックマークの節の箇条書き (`- ` で始まる行) を、そのまま答えにできる文にする。"""
        items = [line.strip() for line in self._section_lines() if line.strip().startswith("- ")]
        if not items:
            return "ブックマークはありません。"
        return "ブックマーク:\n" + "\n".join(items)
