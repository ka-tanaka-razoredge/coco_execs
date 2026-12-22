# Miranda

coco.py から呼ばれる、Hideko・DokuWiki(Do)・Database razoredge との negotiation を所轄するエージェント。

## ディレクトリ構成

| パス | 読み手 | 内容 |
| --- | --- | --- |
| `agent.py` | コード | system prompt の組み立て、ツール定義とハンドラ |
| `configurations/` | LLM | Miranda のプロンプトに渡すもの一式 |
| `configurations/MIRANDA.md` | LLM | 役割と所轄。`agent.py` が system prompt の先頭に入れる |
| `configurations/knowledge/` | LLM | ドメイン知識(`.yaml` / `.yml` のみ読み込まれる) |
| `tools/` | コード | Miranda が呼ぶ accessor / 配下エージェント |
| `documents/` | 人間 | 構想・設計メモ。ここに書いた内容は LLM には渡らない |

## tools

Coco の LLM 呼び出しに渡す Miranda 関係のツールは `miranda` だけ。Coco は依頼文を Miranda に渡し、Miranda の答えをまとめ直さずに返す。下の表のツールはどれも Coco の LLM 呼び出しには渡さない(`hideko`・`andy`・`yukari` は `/tools` でだけ指定できる)。

| ツール | 対象 |
| --- | --- |
| `query_razor_edge` | Database razoredge(read-only SQL)。Andy のツール(`andy/tools/`)。Miranda の LLM 呼び出しにも Coco の LLM 呼び出しにも渡さない |
| `hideko` | Hideko(自然言語 → SailingShip JSON) |
| `generate_discs` | Hideko のツール(`hideko/tools/`)。中身は `hideko` と同じで冗長だが、Andy・Yukari と同じく agent が自分のツールを持つ形にそろえるために置く。Miranda の LLM 呼び出しにも Coco の LLM 呼び出しにも渡さない |
| `andy` | Andy(自然言語の質問 → read-only SQL → 結果から回答)。Database razoredge の担当 |
| `yukari` | Yukari(依頼 → `get_tweets` / `wiki_do` / `search_do_catalogs` を呼ぶ → 結果から回答)。tweets と DokuWiki(Do)の担当 |
| `get_tweets` | Database razoredge.[tweets, tweet_relations] への照会。Yukari のツール(`yukari/tools/`)。Miranda の LLM 呼び出しにも Coco の LLM 呼び出しにも渡さない |
| `wiki_do` | DokuWiki(Do)。Yukari のツール(`yukari/tools/`)。Miranda の LLM 呼び出しにも Coco の LLM 呼び出しにも渡さない |
| `search_do_catalogs` | DokuWiki(Do)の実例集(catalog.*)の写しの検索(RAG)。写しは `yukari/configurations/rag/catalogs/`(git の対象外)、取り込み直しは `python -m tools.miranda.tools.yukari.import_rag`。Yukari のツール(`yukari/tools/rag.py`)。Miranda の LLM 呼び出しにも Coco の LLM 呼び出しにも渡さない |

## /tools による Routing

`/tools hideko, andy, yukari <依頼文>` のように直属の agent を指定すると、依頼文の符帳 `#ツール名` で担当をコードが決める(Workflow の Routing)。当たった agent は `/tools` に書いた順に呼び、符帳がなければ指定した agent だけをツールとして渡した Miranda の LLM 呼び出しに任せる。詳細は `.coco/skills/tools/SKILL.md`。

## Database razoredge の担当の分け方

Database razoredge のうち、`tweets` と `tweet_relations` は特殊なテーブルで、Andy の担当ではない。

- Andy: `tweets` と `tweet_relations` を除く Database razoredge
- Yukari: `tweets` と `tweet_relations`(`get_tweets` 経由。依頼文に tweet という語があるときだけ呼ぶ)

Andy のプロンプト(`tools/andy/configurations/ANDY.md`)には、この2テーブルを「担当外」として書いてある(Yukari の名前は出さない)。

## 構想

`tools/` に次の accessor を用意する予定。

- https://razor-edge.net/next/devil への accessor
- https://razor-edge.net/next/theory への accessor

実装したら、上の tools の表と `configurations/MIRANDA.md` の所轄にも追記する。
