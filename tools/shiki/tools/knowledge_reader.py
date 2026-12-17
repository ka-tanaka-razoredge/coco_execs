"""Shiki の knowledge (configurations/knowledge/*.md) を見出しで節に分け、キーワードで探す。

knowledge は system prompt にも入っているが、ツールを渡すと llama31 は必ずツールを呼び、knowledge で
答えずに wiki_it を探しに行った (実機で確認。モデルのチャットテンプレートが「関数を呼べ」と指示するため)。
そこで knowledge もツールで引けるようにする。
"""

import re
from pathlib import Path

from tools.shiki.helpers.configuration_loader import KNOWLEDGE_DIR, SKIPPED_FILE_NAMES


HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
# 3 文字以上の英数字の語 (windows, program など)
ASCII_WORD = re.compile(r"[a-z0-9_]{3,}")
# 日本語 (かな・漢字) の文字。日本語は空白で区切られないので、2 文字ずつの組で当てる
JAPANESE_CHAR = re.compile(r"[぀-ヿ㐀-鿿]")
# 見出しに含まれる語の点と、本文だけに含まれる語の点。見出しを重く見て、本文が長い節が有利にならないようにする
# (`Windows起動時にprogramを実行したい` で、「実行」「した」が当たる長い節が「起動Listener」に勝っていた。実機で確認)
HEADING_POINTS = 3
BODY_POINTS = 1
MAX_SECTIONS = 3
NOT_FOUND = "knowledge に見つかりません。wiki_it を探してください。"


def _japanese_bigrams(text: str) -> set[str]:
    """2 文字ずつの組のうち、少なくとも 1 文字が日本語のもの (英字だけの組は別の語に当たりやすいので使わない)。"""
    text = re.sub(r"\s+", "", text.lower())
    pairs = (text[i:i + 2] for i in range(len(text) - 1))
    return {pair for pair in pairs if JAPANESE_CHAR.search(pair)}


def _keys(keyword: str) -> set[str]:
    """キーワードから取り出す、当てるための語: 3 文字以上の英数字の語と、日本語を含む 2 文字の組。

    LLM は空白を入れずに質問文の大半をキーワードにすることがあるので、空白では区切らない。
    """
    keyword = keyword.lower()
    return set(ASCII_WORD.findall(keyword)) | _japanese_bigrams(keyword)


class KnowledgeReader:
    def __init__(self, knowledge_dir: Path = KNOWLEDGE_DIR):
        self.knowledge_dir = knowledge_dir

    def _files(self) -> list[Path]:
        if not self.knowledge_dir.is_dir():
            return []
        return sorted(
            path
            for path in self.knowledge_dir.rglob("*.md")
            if path.is_file() and path.name not in SKIPPED_FILE_NAMES
        )

    def sections(self) -> list[dict]:
        """`#` 〜 `###` の見出しで分けた節 ({file, heading, text})。

        heading は見出しの経路 (例 `Windows > 起動Listener`)。コードブロック (```) の中の `#` は見出しにしない。
        本文のない節 (下に小見出しがあるだけの見出しなど) は入れない。
        """
        result = []
        for path in self._files():
            stack: list[str] = []
            body: list[str] = []
            in_code = False

            def flush() -> None:
                text = "\n".join(body).strip()
                if text:
                    result.append({"file": path.name, "heading": " > ".join(stack), "text": text})

            for line in path.read_text(encoding="utf-8").splitlines():
                if line.lstrip().startswith("```"):
                    in_code = not in_code
                match = None if in_code else HEADING.match(line)
                if match:
                    flush()
                    level = len(match.group(1))
                    stack = stack[: level - 1] + [match.group(2).strip()]
                    body = []
                else:
                    body.append(line)
            flush()
        return result

    def search(self, keyword: str) -> str:
        """キーワードに合う節 (1 位の点の半分以上の節、最大 MAX_SECTIONS 個) の本文。なければ NOT_FOUND。

        キーワードから取り出した語 (_keys) ごとに、見出しに含まれれば HEADING_POINTS、本文だけなら BODY_POINTS
        を足す (大文字小文字は区別しない)。例 `Windows起動時` は windows と「起動」で「Windows > 起動Listener」に当たる。
        同じ点の節は、ファイルと節の順に並べる。
        """
        keys = _keys(keyword)

        def score(section: dict) -> int:
            heading = section["heading"].lower()
            body = section["text"].lower()
            return sum(
                HEADING_POINTS if key in heading else BODY_POINTS if key in body else 0 for key in keys
            )

        scored = sorted(((score(section), section) for section in self.sections()), key=lambda item: -item[0])
        top = scored[0][0] if scored else 0
        # 1 位の点の半分に届かない節は返さない。返すと LLM が聞かれていない節の話まで答えに書いた (実機で確認)
        hits = [section for points, section in scored if points > 0 and points * 2 >= top]
        if not hits:
            return NOT_FOUND
        return "\n\n".join(
            f"## {section['heading']} ({section['file']})\n{section['text']}" for section in hits[:MAX_SECTIONS]
        )
