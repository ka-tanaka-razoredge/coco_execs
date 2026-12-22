"""実例集のページを Do の Wiki から取り込み直す (tools/rag.py を参照)。

    .venv/bin/python -m tools.miranda.tools.yukari.import_rag [page id ...]

page id を省くと rag.RAG_PAGES を取り込む。WIKI_DO_USER / WIKI_DO_PASSWORD が要る。
"""

import sys

from .agent import get_wiki_do
from .tools import rag


def main(argv: list[str]) -> int:
    pages = argv or list(rag.RAG_PAGES)
    for path in rag.import_pages(get_wiki_do(), pages):
        count = len(rag.split_passages(path.stem, path.read_text(encoding="utf-8")))
        print(f"{path}: {count} passages")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
