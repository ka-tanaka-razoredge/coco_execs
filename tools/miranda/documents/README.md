# Miranda

coco.py から呼ばれる、Hideko・DokuWiki(Do)・Database razoredge との negotiation を所轄するエージェント。

## ディレクトリ構成

| パス | 読み手 | 内容 |
| --- | --- | --- |
| `agent.py` | コード | system prompt の組み立て、ツール定義とハンドラ |
| `configurations/` | LLM | Miranda のプロンプトに渡すもの一式 |
| `configurations/MIRANDA.md` | LLM | 役割と所轄。`agent.py` が system prompt の先頭に入れる |
| `knowledge/` | LLM | ドメイン知識(`.yaml` / `.yml` のみ読み込まれる) |
| `tools/` | コード | Miranda が呼ぶ accessor / 配下エージェント |
| `documents/` | 人間 | 構想・設計メモ。ここに書いた内容は LLM には渡らない |

## tools

| ツール | 対象 |
| --- | --- |
| `wiki_do` | DokuWiki(Do) |
| `query_razor_edge` | Database razoredge(read-only SQL)。Andy のツール(`andy/tools/`)。Miranda 自身の LLM には渡さず、Coco にだけ見せる |
| `get_tweets` | Database razoredge.tweets |
| `hideko` | Hideko(自然言語 → SailingShip JSON) |
| `andy` | Andy(自然言語の質問 → read-only SQL → 結果から回答)。Database razoredge の担当 |

## Database razoredge の担当の分け方

Database razoredge のうち、`tweets` と `tweets_relation` は特殊なテーブルで、Andy の担当ではない。今後追加する予定のエージェント Yukari の担当とする。

- Andy: `tweets` と `tweets_relation` を除く Database razoredge
- Yukari(未実装): `tweets` と `tweets_relation`。`get_tweets` も Yukari に移す想定

Andy のプロンプト(`tools/andy/configurations/ANDY.md`)には、この2テーブルを「担当外」として書いてある(Yukari の名前は出さない)。`configurations/MIRANDA.md` の `get_tweets` の行は、Yukari を実装するときにまとめて書き換える。

## 構想

`tools/` に次の accessor を用意する予定。

- https://razor-edge.net/next/devil への accessor
- https://razor-edge.net/next/theory への accessor

実装したら、上の tools の表と `configurations/MIRANDA.md` の所轄にも追記する。
