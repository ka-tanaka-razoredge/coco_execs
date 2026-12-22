"""ユーザーの言葉の用語集。依頼文に用語集の語があれば、その場に言い換えを添える。

llama31 は「見繕う」のような語の意味を取り違える (「整理する」と説明した。実機で確認)。
毎回言い換えを書かなくて済むよう、Coco の入口 (coco._ask) で、すべての入力に添える。
言い換えを依頼文のすぐ横に置くのは、プロンプトの奥に書いた指示を llama31 が見落としやすいため。

用語集は knowledge/glossary/glossary.md (git の対象外)。1 行に 1 語、次の形で書く:

    - 見繕う: ふさわしいものを選んで揃える

ほかの行 (見出しや説明) は読み飛ばす。knowledge/ のサブフォルダの .md なので、Coco の RAG には読まれない。
"""

import logging
import re
from pathlib import Path


logger = logging.getLogger(__name__)

GLOSSARY_FILE = Path(__file__).resolve().parent / "knowledge" / "glossary" / "glossary.md"

_ENTRY_PATTERN = re.compile(r"^\s*[-*]\s+(?P<term>[^:：]+?)\s*[:：]\s*(?P<meaning>\S.*?)\s*$")
_TRAILING_HIRAGANA = re.compile(r"[ぁ-ゖ]+$")

_cache: dict[Path, tuple[float, list[dict]]] = {}


def parse_glossary(text: str) -> list[dict]:
    """用語集の本文から {term, meaning} の一覧を作る。長い語を先に並べる (短い語が長い語の一部に当たらないように)。"""
    entries = []
    for line in text.splitlines():
        match = _ENTRY_PATTERN.match(line)
        if match:
            entries.append({"term": match.group("term"), "meaning": match.group("meaning")})
    return sorted(entries, key=lambda entry: -len(entry["term"]))


def load_glossary(path: Path | None = None) -> list[dict]:
    """用語集を読む。ファイルがなければ空。更新時刻が変わるまでは前に読んだ結果を使う。"""
    path = path or GLOSSARY_FILE
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return []
    cached = _cache.get(path)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    try:
        entries = parse_glossary(path.read_text(encoding="utf-8"))
    except OSError as error:
        logger.warning("Skipping unreadable glossary %s: %s", path, error)
        return []
    _cache[path] = (mtime, entries)
    return entries


def _term_pattern(term: str) -> re.Pattern:
    """語に当てる正規表現。「見繕う」のように送り仮名で終わる語は、語幹 (見繕) と後に続くひらがなに当てる。

    こうすると「見繕って」「見繕った」「見繕い」のような活用にも当たる。
    ひらがなだけの語や、送り仮名のない語 (Kadenz など) は、そのままの形に当てる。
    """
    stem = _TRAILING_HIRAGANA.sub("", term)
    if stem and stem != term:
        return re.compile(re.escape(stem) + r"[ぁ-ゖ]*")
    return re.compile(re.escape(term), re.IGNORECASE)


def annotate(text: str, entries: list[dict] | None = None) -> str:
    """text に用語集の語があれば、最初に出てきた所のすぐ後に「（語: 言い換え）」を添える。

    言い換えがすでに text にあるとき (添えた後の文をもう一度通したときなど) は、その語には添えない。
    """
    if not isinstance(text, str) or not text:
        return text
    entries = load_glossary() if entries is None else entries
    for entry in entries:
        note = f"（{entry['term']}: {entry['meaning']}）"
        if entry["meaning"] in text:
            continue
        match = _term_pattern(entry["term"]).search(text)
        if match:
            text = text[: match.end()] + note + text[match.end():]
    return text
