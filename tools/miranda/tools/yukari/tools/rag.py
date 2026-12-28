"""Yukari のツール search_knowledge_on_demand: configurations/knowledge_on_demand/ の Markdown を、見出しごとのパッセージで探す。

ツールにしたのは Shiki の search_shiki_knowledge と同じ理由。検索結果を system prompt に足しても、
ツールを渡すと llama31 はそれを使わずに wiki_do を呼び、同じページを何度も読んだ (実機で確認)。

探すのは knowledge_on_demand/ の下の *.md 全部 (サブフォルダも。git の対象外。.gitignore の knowledge_on_demand)。
ファイルを置くだけで探す対象になる。configurations/knowledge/ と違い、全文はプロンプトに入らない。

Do の Wiki の実例集 (catalog.*) の写しは knowledge_on_demand/catalogs/<page id>.md に置く。
Wiki はほとんど更新されないので、写しを持つ。取り込み直すときは次を実行する:

    .venv/bin/python -m tools.miranda.tools.yukari.import_rag [page id ...]

page id を省くと RAG_PAGES を取り込む。
"""

import html
import logging
import math
import re
from pathlib import Path


logger = logging.getLogger(__name__)

# search_knowledge_on_demand が探すフォルダ (サブフォルダも)
KNOWLEDGE_ON_DEMAND_DIR = Path(__file__).resolve().parents[1] / "configurations" / "knowledge_on_demand"
# import_rag が実例集の写しを置くフォルダ
RAG_DIR = KNOWLEDGE_ON_DEMAND_DIR / "catalogs"
# 取り込むページ。どれも見出しごとに実例が 1 件ずつ並んでいる
RAG_PAGES = ("catalog.sport", "catalog.hand", "catalog.form.index", "catalog.www2w")
# 1 パッセージの文字数の目安 (Coco の LEARN_CHUNK_CHARS と同じ)
PASSAGE_CHARS = 550
# ツールが返すパッセージの数の上限
RESULT_LIMIT = 4
NOT_FOUND = "knowledge_on_demand には見つかりません。wiki_do の action=search で探してください。"

SEARCH_KNOWLEDGE_ON_DEMAND_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "search_knowledge_on_demand",
        "description": (
            "Search Yukari's local notes (knowledge_on_demand) by keyword: copies of the Do wiki "
            "catalog pages (examples of Sport, Hand, Form and What We Want To Witness: "
            + ", ".join(RAG_PAGES) + ") and other notes such as the meanings of terms. Returns "
            "matching sections, each headed by [file name / heading]. Use this first for requests "
            "about examples (実例) or terms in the Do wiki, before wiki_do."
        ),
        "parameters": {
            "type": "object",
            "properties": {"keyword": {"type": "string"}},
            "required": ["keyword"],
        },
    },
}
# パッセージの先頭に付ける見出しの数 (近いほうから)。「.」だけの見出しは数えない
HEADING_DEPTH = 2

_HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_DOKUWIKI_HEADING_PATTERN = re.compile(r"^\s*(={2,7})\s*(.*?)\s*={2,7}\s*$")

_cache: dict[Path, tuple[float, list[dict]]] = {}


# ---------- 取り込み ----------

def dokuwiki_to_markdown(page: str, text: str) -> str:
    """DokuWiki の本文を、見出しを Markdown にした文章にする。

    `====== 見出し ======` (= 6 個) が `#`、`== 見出し ==` (= 2 個) が `#####`。
    <style> と <script> は中身ごと、ほかの HTML タグはタグだけ外す。
    """
    text = re.sub(r"<(style|script)\b.*?</\1\s*>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = [f"<!-- page: {page} -->"]
    for line in text.splitlines():
        heading = _DOKUWIKI_HEADING_PATTERN.match(line)
        if heading:
            level = max(1, 7 - len(heading.group(1)))
            lines.append(f"{'#' * level} {heading.group(2) or '.'}")
        elif line.strip():
            lines.append(line.rstrip())
    return "\n".join(lines) + "\n"


def import_pages(wiki, pages=RAG_PAGES, directory: Path | None = None) -> list[Path]:
    """wiki (WikiDo) からページを読み、Markdown にして directory (省くと RAG_DIR) に保存する。空のページは保存しない。"""
    directory = directory or RAG_DIR
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for page in pages:
        text = wiki.get_page(page)
        if not text or not str(text).strip():
            raise ValueError(f"page '{page}' is empty or not found")
        path = directory / f"{page}.md"
        temporary = path.with_suffix(".md.tmp")
        temporary.write_text(dokuwiki_to_markdown(page, text), encoding="utf-8")
        temporary.replace(path)
        written.append(path)
    return written


# ---------- 区切り ----------

def _heading_label(stack: list[str]) -> str:
    named = [heading for heading in stack if heading.strip(" .")]
    return " / ".join(named[-HEADING_DEPTH:])


def split_passages(page: str, text: str) -> list[dict]:
    """Markdown を見出しごとに約 PASSAGE_CHARS 文字のパッセージにする。"""
    passages = []
    stack: list[str] = []
    lines: list[str] = []

    def flush():
        label = _heading_label(stack)
        prefix = f"[{page}{' / ' + label if label else ''}] "
        size = max(100, PASSAGE_CHARS - len(prefix))
        current = ""
        for line in lines:
            for piece in (line[start:start + size] for start in range(0, len(line), size)):
                if current and len(current) + len(piece) + 1 > size:
                    passages.append({"page": page, "heading": label, "content": prefix + current})
                    current = piece
                else:
                    current = f"{current}\n{piece}" if current else piece
        if current:
            passages.append({"page": page, "heading": label, "content": prefix + current})
        lines.clear()

    for line in text.splitlines():
        if line.startswith("<!-- page:"):
            continue
        heading = _HEADING_PATTERN.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            # 飛ばした階層は空にしておく (### のすぐ下に ##### が来たとき)
            stack[:] = (stack + [""] * level)[:level - 1] + [heading.group(2)]
        elif line.strip():
            lines.append(line.strip())
    flush()
    return passages


def load_passages(directory: Path | None = None) -> list[dict]:
    """directory (省くと KNOWLEDGE_ON_DEMAND_DIR) の下の *.md を、サブフォルダも含めてパッセージにする。

    パッセージの [page id] はファイル名から .md を除いたもの (catalogs/catalog.sport.md なら catalog.sport)。
    """
    directory = directory or KNOWLEDGE_ON_DEMAND_DIR
    if not directory.is_dir():
        return []
    passages = []
    for path in sorted(directory.rglob("*.md")):
        try:
            mtime = path.stat().st_mtime
            cached = _cache.get(path)
            if cached is None or cached[0] != mtime:
                cached = (mtime, split_passages(path.stem, path.read_text(encoding="utf-8")))
                _cache[path] = cached
        except OSError as error:
            logger.warning("Skipping unreadable Yukari knowledge_on_demand file %s: %s", path, error)
            continue
        passages.extend(cached[1])
    return passages


# ---------- 検索 ----------

# 依頼文によく出るが、実例を探す手がかりにならない英語の語
_ENGLISH_STOP_WORDS = {
    "a", "about", "an", "and", "any", "are", "brief", "do", "does", "example", "examples", "for",
    "how", "in", "is", "me", "of", "on", "please", "show", "tell", "the", "to", "what", "which", "with",
}
_HIRAGANA_ONLY = re.compile(r"^[ぁ-ん]+$")


def search_terms(query: str) -> set[str]:
    """英数字は語ごと、日本語は 2 文字ずつ (Coco の _search_terms と同じ区切り方)。

    Coco と違い、ひらがなだけの 2 文字 (「ください」の「くだ」など) と、英語のよくある語は除く。
    これらは長いパッセージに多く当たり、関係のない節を上位にするため (実機の Wiki で確認)。
    """
    terms = {
        term
        for term in re.findall(r"[a-z0-9_]+|[一-龯ぁ-んァ-ンー]{2,}", query.lower())
        if term not in _ENGLISH_STOP_WORDS and not _HIRAGANA_ONLY.match(term)
    }
    for text in re.findall(r"[一-龯ぁ-んァ-ンー]{2,}", query):
        terms.update(
            pair
            for pair in (text[index:index + 2] for index in range(len(text) - 1))
            if not _HIRAGANA_ONLY.match(pair)
        )
    return terms


def retrieve(query: str, limit: int = RESULT_LIMIT, directory: Path | None = None) -> list[dict]:
    """query の語を多く含むパッセージを、点の高い順に limit 件返す。1 語も含まないものは返さない。

    語の点は、出てくる回数に、その語の珍しさ (log(全パッセージ数 / その語を含むパッセージ数)) を掛けたもの。
    多くのパッセージに出る語 (「実例」など) は軽く、少ないものに出る語 (smash など) は重くなる。
    """
    terms = search_terms(query)
    passages = load_passages(directory)
    if not terms or not passages:
        return []
    texts = [passage["content"].lower() for passage in passages]
    weights = {}
    for term in terms:
        found = sum(1 for text in texts if term in text)
        if found:
            weights[term] = math.log(1 + len(texts) / found)
    scored = []
    for index, text in enumerate(texts):
        score = sum(text.count(term) * weight for term, weight in weights.items())
        if score:
            scored.append((-score, index, passages[index]))
    ranked = sorted(scored)
    # 1 位の点の半分に届かないものは返さない (Shiki の search_shiki_knowledge と同じ。
    # 返すと、聞かれていない節の話まで答えに書く)
    top = -ranked[0][0] if ranked else 0
    return [passage for score, _, passage in ranked[:limit] if -score * 2 >= top]


def search_knowledge_on_demand(keyword: str, directory: Path | None = None) -> str:
    """ツール search_knowledge_on_demand の本体。見つかったパッセージをつなげて返す。なければ NOT_FOUND。"""
    if not isinstance(keyword, str) or not keyword.strip():
        raise ValueError("keyword is required")
    passages = retrieve(keyword, directory=directory)
    if not passages:
        return NOT_FOUND
    return "\n\n".join(passage["content"] for passage in passages)

