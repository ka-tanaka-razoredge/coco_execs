"""変換例の embedding インデックス (indexes/examples.embeddings.json) を作り直す。

変換例 (configurations/examples/*.json) を足したり inputs を変えたりしたら、これを実行する。
作り直すまでは、その例は類似度を付けられず、並べた例の後ろに回る (ログに警告が出る)。

使い方 (coco_execs から。embedding サーバ ~/chroma/embedding_server_for_coco.py を先に起動しておく):
    .venv/bin/python tools/miranda/tools/hideko/build_example_index.py

embedding サーバの URL やモデルは Hideko と同じ環境変数 (HIDEKO_EMBEDDING_URL, HIDEKO_EMBEDDING_MODEL) で切り替える。
失敗したら標準エラーに理由を出して終了コード 1 (インデックスは書き換えない)。
"""

import os
import sys

if __package__:
    from .helpers.configuration_loader import load_examples
    from .helpers.example_index import INDEX_FILE, build_index
else:
    # ファイルを直接実行したとき: hideko をトップレベルのパッケージとして読み込み、
    # 親の tools.miranda (MirandaAgent) を import しないようにする
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from hideko.helpers.configuration_loader import load_examples
    from hideko.helpers.example_index import INDEX_FILE, build_index


def main() -> int:
    examples = load_examples()
    try:
        index = build_index(examples)
    except RuntimeError as error:
        print(f"build_example_index: {error}", file=sys.stderr)
        return 1
    phrasings = sum(len(item["inputs"]) for item in index["items"])
    print(f"{len(index['items'])} examples ({phrasings} inputs) indexed with {index['model']} -> {INDEX_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
