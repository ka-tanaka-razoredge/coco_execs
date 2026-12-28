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
| `yukari` | Yukari(依頼 → `get_tweets` / `wiki_do` / `search_knowledge_on_demand` を呼ぶ → 結果から回答)。tweets と DokuWiki(Do)の担当 |
| `get_tweets` | Database razoredge.[tweets, tweet_relations] への照会。Yukari のツール(`yukari/tools/`)。Miranda の LLM 呼び出しにも Coco の LLM 呼び出しにも渡さない |
| `wiki_do` | DokuWiki(Do)。Yukari のツール(`yukari/tools/`)。Miranda の LLM 呼び出しにも Coco の LLM 呼び出しにも渡さない |
| `search_knowledge_on_demand` | `yukari/configurations/knowledge_on_demand/` の `*.md`(サブフォルダも。DokuWiki(Do)の実例集(catalog.*)の写しや用語のメモ)の検索(RAG)。写しは `yukari/configurations/knowledge_on_demand/catalogs/`(git の対象外)、取り込み直しは `python -m tools.miranda.tools.yukari.import_rag`。Yukari のツール(`yukari/tools/rag.py`)。Miranda の LLM 呼び出しにも Coco の LLM 呼び出しにも渡さない |

## /tools による Routing

`/tools hideko, andy, yukari <依頼文>` のように直属の agent を指定すると、依頼文の符帳 `#ツール名` で担当をコードが決める(Workflow の Routing)。当たった agent は `/tools` に書いた順に呼び、符帳がなければ指定した agent だけをツールとして渡した Miranda の LLM 呼び出しに任せる。詳細は `.coco/skills/tools/SKILL.md`。

## Database razoredge の担当の分け方

Database razoredge のうち、`tweets` と `tweet_relations` は特殊なテーブルで、Andy の担当ではない。

- Andy: `tweets` と `tweet_relations` を除く Database razoredge
- Yukari: `tweets` と `tweet_relations`(`get_tweets` 経由。依頼文に tweet という語があるときだけ呼ぶ)

Andy のプロンプト(`tools/andy/configurations/ANDY.md`)には、この2テーブルを「担当外」として書いてある(Yukari の名前は出さない)。

## Hideko と Yukari の RAG実装

- **Hideko の `knowledge/on_demand/`: Boolean retrieval(ブール検索)**。人がファイルの先頭に書いた `keywords`(索引語)が入力にあるかだけを見る。点は付けず、当たる・当たらないの二択で、当たった知識はすべて入れる。LLM まわりでは keyword-triggered retrieval とも呼び、lorebook(World Info)はこの方式
- **Yukari の `knowledge_on_demand/`: Sparse retrieval(TF-IDF)**。依頼文の語を本文そのもの(パッセージ)と突き合わせ、点の高い順に並べて上位を返す。点は「語の出てくる回数(TF) × log(1 + 全パッセージ数 / その語を含むパッセージ数)(IDF)」の合計

| | Boolean retrieval(Hideko) | Sparse retrieval / TF-IDF(Yukari) |
| --- | --- | --- |
| 照合する相手 | 人が付けた索引語(`keywords`)だけ | 本文そのもの |
| 点 | なし | TF × IDF |
| 結果 | 当たったものを全部(順位なし) | 点の順に上位 4 件 |
| 当たり方 | 索引語がなければ、関係があっても当たらない | 依頼文の語が少しでも本文にあれば当たりうる。そのため件数と点で足切りする |

Yukari の点は TF-IDF。`search_terms` でひらがなだけの 2 文字と英語のよくある語を除いているのは、長いパッセージに多く当たるこれらの語で関係のない節が上位になるのを防ぐため。

詳しくは各 README を参照([Hideko](../tools/hideko/documents/README.md) の「必要なときだけ渡す知識」、[Yukari](../tools/yukari/documents/README.md) の「実例集の検索 (RAG)」)。

### 実装の比較

| | Hideko の on_demand | Yukari の knowledge_on_demand |
| --- | --- | --- |
| 検索の種類 | Boolean retrieval | Sparse retrieval(TF-IDF) |
| 置き場所 | `hideko/configurations/knowledge/on_demand/*.md` | `yukari/configurations/knowledge_on_demand/catalogs/<page id>.md` |
| 知識の中身 | 生成のための規則(type ごとの部品の形など)。LLM に読ませるために人が書く | Do の Wiki の実例集の写し。人が読むために書かれたページを `import_rag` で取り込む |
| 量 | 少数(2026-12-25 時点で 3 ファイル) | 4 ページ。1 ページが長く、全文は入れられない |
| 知識の単位 | 1 つの知識 = 1 ファイルを丸ごと | 見出しごとに約 550 文字に切ったパッセージ |
| 手がかり | 人がファイルの先頭に書いた `keywords` と、変換例に書いた `"knowledge"` | なし。依頼文の語(英単語と日本語の 2 文字ずつ)を本文と突き合わせる |
| 選び方 | (a) 入力に `keywords` がある (b) その知識を書いた変換例が、embedding の近い上位 3 件に入り、会話に入った | 語の出てくる回数 × 語の珍しさの点が高い順に最大 4 件。1 位の点の半分に届かないものは捨てる |
| 選ぶ件数 | 当たったものは全部(文字数の上限の範囲で) | 上位 4 件まで |
| いつ選ぶか | 毎回(`build_messages`) | 依頼文に `catalog`・`実例`・`例`・`見繕`・`選` があるとき(先読み)と、LLM がツール `search_knowledge_on_demand` を呼んだとき |
| 渡し方 | system prompt の後ろに足す | ツールの結果として会話に入れる(先読みも、LLM が呼んだのと同じ形) |
| 当たらないとき | 足さない(常に入る `knowledge/` と変換例だけで生成する) | 先読みなら入れない。ツールなら「見つかりません」を返し、`wiki_do` で探させる |
| 知識を変えたとき | ファイルを直せばすぐ反映。インデックスは要らない(embedding のインデックスは変換例の `inputs` だけから作る) | `import_rag` で取り込み直せばすぐ反映(更新時刻を見て区切り直す) |

### 違いが出るところ

- **知識の書き手(検索の種類が分かれるもと)**: on_demand は Hideko のために人が書く知識なので、1 つの知識を 1 ファイルにまとめ、どの入力で要るか(`keywords`)も書いておける。索引語があるので Boolean retrieval で足りる。Yukari の写しは Wiki のページそのもので、索引語を書く場所がなく、1 ページに実例がいくつも並ぶ。そのため見出しで切り、本文との一致の度合い(TF-IDF)で選ぶ
- **当て方の厳しさ**: Boolean retrieval の on_demand は、`keywords` の一致(英数字は語の単位。`Ms` は `Msg` に当たらない)で当たるか当たらないかが決まる。TF-IDF の Yukari は何かが当たりやすいので、関係のない節まで答えに書かないよう、件数(4 件)と点(1 位の半分)で切る
- **embedding の使い方**: Hideko では、on_demand の知識は変換例の選び方(BGE-M3 の embedding)に連れて入ることがある。Yukari は embedding を一切使わず、embedding サーバがなくても動く
- **渡し方**: Hideko はツールを使わない生成なので、system prompt に足せば読まれる。Yukari はツールを渡す呼び出しで、検索結果を system prompt に足しても llama31 はそれを使わずに `wiki_do` で同じページを何度も読んだ(実機で確認。`yukari/tools/rag.py` の docstring)。そのため、ツールの結果の形で渡している
- **文字数の上限**: Hideko は on_demand の知識も `HIDEKO_PROMPT_CHAR_LIMIT` に含めて数え、`keywords` で入る知識が変換例より先に枠を取る。Yukari の結果は、ほかのツールの結果と合わせて 1 回の依頼で合計 12000 文字(`TOTAL_RESULT_CHAR_LIMIT`)に収める

## 構想

`tools/` に次の accessor を用意する予定。

- https://razor-edge.net/next/devil への accessor
- https://razor-edge.net/next/theory への accessor

実装したら、上の tools の表と `configurations/MIRANDA.md` の所轄にも追記する。
