"""Hideko を Coco / Miranda を介さずに単体で動かす入口。

使い方 (引数は自然言語だけ。複数の引数は空白でつないで1つの文にする):
    python tools/miranda/tools/hideko "青いボタンを2つ並べた船を作って"
    python -m tools.miranda.tools.hideko "..."   (coco_execs から)
    python tools/miranda/tools/hideko            (引数なし・空文字でも LLM に送る。default SailingShip が返る想定)

SailingShip の JSON (without_sb なら disc 1つ) を人が読みやすい形 (インデント2) で標準出力に出す。失敗したら標準エラーに理由を出して終了コード 1。
LocalAI の URL やモデルは従来どおり環境変数 (LOCALAI_URL, HIDEKO_MODEL など) で切り替える。

規約: この CLI は server.py (Web API) に追従する。入力の扱い・出力の形・失敗の扱いは server.py に合わせ、
server.py を変えたら同じ変更でここも合わせる (documents/README.md「規約: CLI は server.py に追従する」)。
"""

import json
import os
import sys

if __package__:
    from .agent import generate_discs
else:
    # ディレクトリを直接実行したとき: hideko をトップレベルのパッケージとして読み込み、
    # 親の tools.miranda (MirandaAgent) を import しないようにする
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from hideko.agent import generate_discs


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    text = " ".join(args).strip()
    try:
        # 空でもそのまま渡す (generate_discs が LLM に送る)
        print(json.dumps(generate_discs(text), ensure_ascii=False, indent=2))
    except (ValueError, RuntimeError) as error:
        print(f"hideko: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
