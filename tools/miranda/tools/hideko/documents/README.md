# Hideko

自然言語を domestic JSONに変換可能な文字列 に変換して返す Miranda 配下のエージェント。

## ディレクトリ構成

[specifications/00000100.md の directories](specifications/00000100.md#directories) を参照。

## Web API として動かす

Coco / Miranda を介さず、Hideko だけを別プロセスの API サーバとして起動できる(`server.py`)。

```bash
cd coco_execs
.venv/bin/python tools/miranda/tools/hideko/server.py   # 既定は 127.0.0.1:8830
HIDEKO_HOST=0.0.0.0 HIDEKO_PORT=8830 HIDEKO_CORS_ORIGINS=http://localhost:3000 .venv/bin/python tools/miranda/tools/hideko/server.py
```

| メソッド / パス | 入力 | 出力 |
| --- | --- | --- |
| `POST /hideko` | `{"text": "<自然言語>"}` | SailingShip(`without_sb` なら disc 1つ)を整形(インデント2、日本語はそのまま)して返す。`text` が `null`・空文字(空白だけも含む)でも LLM に送り(空の代わりに「指定なし」を送る)、変換例どおり default SailingShip が返る想定。`text` キーは省略されない前提(省略すると 422)。LocalAI の失敗なら 502(`{"detail": "..."}`) |
| `GET /health` | なし | `{"status": "ok"}` |

- `HIDEKO_CORS_ORIGINS`: ブラウザ(SailingShip)から呼ぶときに許可するオリジン。カンマ区切りで指定し、未指定なら CORS ヘッダを付けない
- LocalAI の設定(`LOCALAI_URL`, `HIDEKO_MODEL` など)は CLI と同じ
- 公開範囲は Tailscale の ACL で 157.7.196.174 に限る。アプリ側では送信元 IP を絞らない

### 規約: CLI は server.py に追従する

`server.py`(Web API)が正。CLI(`__main__.py`)の振る舞いは `server.py` に合わせる。

- 対象: 入力の扱い(`null`・空文字の扱いなど)、出力の形と整形(インデント2、日本語はそのまま)、失敗の扱い(API の 400 / 502 に当たるものは、CLI では標準エラーに理由を出して終了コード 1)
- `server.py` の振る舞いを変えたら、同じ変更で `__main__.py` とテスト(`tests/test_hideko.py` の `HidekoCliTests`)も合わせる
- CLI だけを先に変えない。CLI に必要な変更は、まず `server.py` に入れる

## Hidekoが実装しているRAG

few-shotならびにlorebook

## 変換例 (few-shot) の仕組み

渡し方・選び方・変換例を足す・直す・消すときの手順は [specifications/few-shot.md](specifications/few-shot.md) を参照。

## SailingShip と domestic JSON

Hideko が生成する JSON(domestic JSON)は、**Tank に載せる disc の配列** である。
DB の `sailing_ships.json` 列に保存され、アプリが disc ごとに React コンポーネントへ組み立てる。
type ごとのプロパティは `configurations/knowledge/disc-types.md`、実データの分布は `documents/data-profile.md` を参照。

### 組み立ての要点
- disc は平らなオブジェクト。必須は事実上 `identifier`(文字列。Tank 内の DOM id とイベントの宛先になる)と `type`。
- 位置とサイズ: `top` / `left` / `width` / `height`(px の数値)、`z`、`transform`(CSS 文字列)、`rotateY`、`duration`。
- 面ごとの中身: `contentsForFrontInner` / `contentsForFrontOuter` / `contentsForBottomInner` / `contentsForBottomOuter` / `contentsForBackInner` / `contentsForBackOuter` / `contentsForCeilingOuter`。**HTML 文字列**(`dangerouslySetInnerHTML`)。Disc では文字列配列も可で `join('')` される。
- 入れ子: `Magazine` / `PastOrFuture` / `Foundation` は `discs`(disc 配列)を持つ。
- `DiscForReadyMade` は `subType` に応じた既製部品を、`views` で指定した面に描く。部品のプロパティは `subType` を camelCase にしたキー(`matrix`, `ms`, `cluster`, `bottle`, `reel`, `sailingShip`, `spinner`, `reactFlow`)の下に置く。
- `subType: 'SailingShip'` は別の SailingShip(Tank)を入れ子にする。

### 生成で目指す形(現行の書き方)
2025年以降の主流は、`Foundation` を器にして、その `discs` に disc を並べる形。
Hideko の既定の形(Foundation 1つの中に Sail と Disc のペアを置く。位置の決め方を含む)は `configurations/HIDEKO.md` を正とする。ここには書き写さない。
例(2組のとき):
```json
[
  {
    "type": "Foundation", "identifier": "id-lane-", "top": 0, "left": 0,
    "discs": [
      { "type": "Sail", "identifier": "id-", "left": 0, "top": 0, "contentsForFrontInner": "主題1" },
      { "type": "Disc", "identifier": "id-", "left": 0, "top": 0, "contentsForFrontInner": "<div>…</div>" },
      { "type": "Sail", "identifier": "id-", "left": 116, "top": 0, "contentsForFrontInner": "主題2" },
      { "type": "Disc", "identifier": "id-", "left": 116, "top": 0, "contentsForFrontInner": "<div>…</div>" }
    ]
  }
]
```

LLM には、使ってよい HTML、`identifier` のプレースホルダ(`"id-"`、Foundation は `"id-lane-"`。一意な値への振り直しは後処理)などの書き方を、`configurations/HIDEKO.md` と `configurations/rules/` で伝えている。

## ドメイン知識の置き場所

ドメイン知識は `configurations/knowledge/` に書く。
対象は、出力スキーマ、用語集(同義語やコード値の対応)など。`knowledge/` の下のファイルは、`knowledge/on_demand/` を除いてすべて system prompt に入る。
変換例(few-shot)は `knowledge/` ではなく `configurations/examples/` に置く([specifications/few-shot.md](specifications/few-shot.md) を参照)。

`knowledge/` の下に置かない理由:

- 渡し方が違う。`knowledge/` は system prompt に入る文章(`on_demand/` も system prompt の後ろに足す)。変換例は system prompt に入れず、user / assistant の会話のターンとして渡し、embedding の類似度で選ぶ。ディレクトリの区別を渡し方の区別にそろえている
- 置くと壊れる。`build_system_prompt` は `knowledge/` の下を再帰的に読み(`.json` も対象。外すのは `on_demand/` だけ)、すべて system prompt に入れる。`knowledge/examples/` に置くと、変換例が system prompt にも全件入り、会話のターンと二重になって文字数の上限を食う

### 必要なときだけ渡す知識 (`knowledge/on_demand/`)

一部の入力でしか使わない詳しい知識は `knowledge/on_demand/` に置く(`*.md`、1つの知識に1ファイル。ファイル名(拡張子なし)が id)。
常に入れるとプロンプトの枠(`HIDEKO_PROMPT_CHAR_LIMIT`)を食い、変換例が入る余地が減るため。

| ファイル | 中身 | keywords |
| --- | --- | --- |
| `dcoml.md` | DiscForDcoml / DiscForDcosml の行の形 | `dcoml`, `dcosml`, `DiscForDcoml`, `DiscForDcosml`(変換例 `05-dcoml` からも入る) |
| `inheritance.md` | Inheritance の組み立て方 | `Inheritance`, `継承`(変換例 `10-inheritance` からも入る) |
| `ready-made.md` | DiscForReadyMade の subType ごとの部品のプロパティ | `DiscForReadyMade`, `ReadyMade`, `既製`, `Matrix`, `Cluster`, `Ms`, `Bottle`, `Reel`, `Spinner`, `ReactFlow` |

次のどちらかのときだけ、system prompt の後ろに足す(ファイル名の順)。
- 入力に、その知識の keywords のどれかがある。大文字小文字は問わない。英数字の語は語の一部としての出現を数えない(`Ms` は `Msg` に当たらない)
- その知識を `"knowledge"` に書いた変換例を渡し、その例が入力に embedding の近い上位 3 件(`agent.KNOWLEDGE_EXAMPLE_RANK`。pinned の例は数えない)に入る(例: `05-dcoml.json` の `"knowledge": ["dcoml"]`)
  - pinned の例は順位を問わず、その知識を付ける
  - 類似度で並べられないとき(embedding サーバが止まっているなど)は、変換例からは知識を付けない(keywords で入る知識だけになる)
  - 上位に限るのは、変換例が全部枠に収まるとき、知識まで毎回入ってしまうため

文字数は上限に含めて数える。keywords で入る知識は変換例より先に枠を取り、変換例から入る知識はその例の文字数に足して数える(枠に収まらない例は、その知識ごと入らない)。

keywords はファイルの先頭に書く(なくてもよい。そのときは変換例からだけ入る)。
```markdown
---
keywords: dcoml, DiscForDcoml
---

## 本文
```

- `disc-types.md` の type 一覧には、on_demand に移した type の名前と subType の値を残す(HIDEKO.md と rules/ の「一覧にある値だけを使う」を成り立たせるため)
- `SailingShip` は入力によく出る語なので、`ready-made.md` の keywords に入れていない(subType `SailingShip` の説明は入力に `ReadyMade` などがあるときだけ入る)
- 変換例に `"knowledge"` を足したり変えたりしても、embedding のインデックスの作り直しは要らない(インデックスは `inputs` だけから作る)

#### 手順: on_demand に知識を足すとき

knowledge/on_demandの知識をHidekoに渡す経路は2件ある。[自然文に知識fileのkeywordsが含まれる場合，たとえば入力が「哺乳類と猫の関係」だとします。この文には keyword が無くても、embedding でこの例が近いと判断されれば、inheritance.md も system prompt に入ります]。

1. `configurations/knowledge/on_demand/<id>.md` を作る
   - 1つの知識に1ファイル。ファイル名(拡張子なし)が id になる。`.md` 以外とサブディレクトリの中は読まない
   - 本文が空のファイルは読み飛ばす
   - `knowledge/` は git の対象外なので、ファイルは手元にだけある
2. 先頭に keywords を書く(任意。書かなければ変換例からだけ入る)
   ```markdown
   ---
   keywords: Foo, フー
   ---

   ## 本文
   ```
   - カンマ区切り。大文字小文字は問わない
   - 英数字の keyword は語の一部としての出現を数えない(`Ms` は `Msg` に当たらない)。日本語の keyword は部分一致
   - 入力によく出る語(例: `SailingShip`)は入れない。毎回入って枠を食う
3. 変換例から入れたいときは、その変換例(`configurations/examples/*.json`)に `"knowledge": ["<id>"]` を書く
   - 入るのは、その例が入力に近い上位 3 件(pinned の例は順位を問わない)に入り、かつ会話に入ったとき
   - インデックスの作り直しは要らない
4. 新しい type や subType の説明なら、`knowledge/disc-types.md` の type 一覧にその名前と subType の値を残す(HIDEKO.md と rules/ の「一覧にある値だけを使う」を成り立たせるため)
5. 上の「必要なときだけ渡す知識」の表(ファイル / 中身 / keywords)に行を足す
6. テストを直して流す(coco_execs から)
   - `tests/test_hideko.py` の `test_real_on_demand_knowledge` は、知識の id の一覧をそのまま比べているので、足した id を加える
   - 同じテストは「既定の形の入力(`買い物リスト：牛乳、卵、パン`)がどの keywords にも当たらないこと」も確かめる。当たるなら keywords を見直す
   ```bash
   .venv/bin/python -m unittest tests.test_hideko
   ```
7. 入るか確かめる。keywords を含む入力で、system prompt に `<!-- knowledge/on_demand/<id>.md -->` が入り、文字数が上限に収まるかを見る
   ```bash
   .venv/bin/python -c "from tools.miranda.tools.hideko import agent as h; m = h.build_messages('試したい入力'); print(sum(len(x['content']) for x in m), '<!-- knowledge/on_demand/' in m[0]['content'])"
   ```
   - 実行時はログ `Hideko on-demand knowledge: [...]` にも出る
   - keywords で入る知識は変換例より先に枠を取るので、長い知識を足すと、そのとき入る変換例が減る

#### 実装

```
configurations/knowledge/on_demand/*.md
        │ (1) 読み込み            helpers/configuration_loader.py
        ▼    load_on_demand_knowledge() / mentions()
agent.build_messages(text)
        │ (2) どの知識を入れるか決める
        │ (3) 文字数を数える
        │ (4) system prompt の後ろに足す
        ▼
messages → call_llm
```

常に入る system prompt(`build_system_prompt`)は `knowledge/` を読むときに `exclude=ON_DEMAND_DIR` で on_demand を外す。on_demand の知識が入る道は `build_messages` だけ(テストでも、system prompt に `<!-- knowledge/on_demand/` が入らないことを確かめている)。

##### (1) 読み込み: [helpers/configuration_loader.py](../helpers/configuration_loader.py)

- `load_on_demand_knowledge()`
  - `on_demand/*.md` をファイル名の順に読む(サブディレクトリと `.md` 以外は読まない)
  - 先頭の front matter(`---` で挟んだ部分)を `_FRONT_MATTER` で切り出し、`keywords:` の行をカンマで分ける。front matter は本文から除く
  - 本文が空のファイルは飛ばす
  - 返す値は `{"id": ファイル名(拡張子なし), "keywords": [...], "section": "<!-- knowledge/on_demand/xxx.md -->\n本文"}` の並び。先頭のコメントは prompt の中で出どころを示す目印
- `mentions(text, keywords)`: 入力に keywords のどれかがあるか
  - ASCII だけの keyword は、前後が `A-Za-z0-9_` でないときだけ一致(大文字小文字は問わない)。`Ms` は `Msg` に当たらない
  - それ以外(`継承`・`既製` など)は、小文字にそろえて部分一致
- `load_examples()`: 変換例の `"knowledge"` を読む。文字列の配列でなければ警告を出して空にする

##### (2)〜(4) 組み立て: [agent.py](../agent.py) の `build_messages`

(2) どの知識を入れるか。道は2つ。

| 道 | コード | 条件 |
| --- | --- | --- |
| keywords | `included = {name ... if mentions(text, item["keywords"])}` | 入力に keywords がある。最初に決まる |
| 変換例 | `new_knowledge(example)` | その例が pinned、または類似度の上位 `KNOWLEDGE_EXAMPLE_RANK`(=3)件に入る(`near`)。そのうえで、その例が**実際に会話に入った**ときだけ(`take()` の中で `included.update`) |

- `near` は、pinned でない例を類似度で並べた上位3件。並べられないとき(`ranked is None`)は空
- 変換例の `"knowledge"` に存在しない id が書いてあると警告を出す(`names unknown knowledge`)

(3) 文字数の数え方

- `knowledge_cost(names)` は、本文の長さ + 区切り(`\n\n`)の2文字
- keywords で入る知識は、最初に `used` に足す(system prompt・入力と同じ扱い)
- 変換例から入る知識は、その例の `cost()` に足す。すでに `included` にある知識は数えない。例が枠に収まらなければ、その知識も入らない

(4) 足し方

- `included` の知識を**ファイル名の順**(入ると決まった順ではない)に `"\n\n"` でつなぎ、system prompt の後ろに足す
- 足したものはログに出る: `Hideko on-demand knowledge: [...]`

##### 今の3ファイルの入り方

| id | keywords | 変換例から |
| --- | --- | --- |
| `dcoml` | dcoml, dcosml, DiscForDcoml, DiscForDcosml | `05-dcoml` |
| `inheritance` | Inheritance, 継承 | `10-inheritance` |
| `ready-made` | DiscForReadyMade, ReadyMade, 既製, Matrix, Cluster, Ms, Bottle, Reel, Spinner, ReactFlow | なし |

##### 注意点(2026-12-25 時点。未対応)

1. 上の説明とのずれ: 「類似度で並べられないときは、変換例からは知識を付けない」とあるが、コードでは pinned の例は `near` に関係なく知識を付ける。今の pinned の例(08・09)は `"knowledge"` を持たないので実害はない
2. keywords の知識は上限を超えても入る: system prompt・入力・keywords の知識だけで上限を超えても、警告を出して変換例を入れないだけで、keywords の知識は削らない
3. `near` は「類似度の上位3件」で、「会話に入った例の上位3件」ではない: 4位以下の例が会話に入っても、その例の知識は入らない

`documents/` は人間向けの文書の置き場所なので、ここに書いた内容は LLM には渡らない。

### ファイル形式

`configurations/knowledge/` のファイル形式は自由(Miranda の `configurations/knowledge/` と違い、`.yaml` に限らない)。
推奨する形式は次のとおり。

| 内容 | 形式 | 理由 |
| --- | --- | --- |
| 出力スキーマ | `.json`(JSON Schema) | `jsonschema` でそのまま出力の検証に使える |
| 用語集・コード値の対応 | `.yaml` | 構造化しやすく、コメントも書ける |
| 変換例(few-shot) | `.yaml` | 入力と出力の組を並べやすい |
| 背景説明・判断基準などの文章 | `.md` | 自由な文章を書くのに向いている |

## memo

  - hooks/disc_factory.tsを渡せば即座に理解できるのでは?


## FAQ

### indexes/があるのだからexamples/は要らないのではないか?


| 使うところ | いつ | 使う部分 |
| --- | --- | --- |
| `agent.py` の `build_messages` | **Hideko が呼ばれるたび** | `output`(会話に入れる assistant の発言そのもの)、`inputs`(user の発言)、`pinned`、`knowledge` |

### なぜ indexes/examples.embeddings.json に output を含めないのか?

インデックスは「どの例を選ぶか」(並び順)にだけ使い、会話に入れる中身(`output` など)は呼ばれるたびに `configurations/examples/` から読む。

- **選ぶのに要るのは `inputs` だけ**: インデックスは今回の入力にどの例が近いかを測るためのもの。比べる相手は入力と同じ自然言語の `inputs` で、`output`(disc の JSON)は比べないので embedding にしない
- **正本を1か所にする**: `output` をインデックスにも持つと、同じ内容が2か所に置かれる。インデックスは自動では作り直さないので、作り直し忘れると古い `output` が LLM に渡る。今の形なら `output` や `pinned` を直しても作り直しは要らず、すぐ反映される。インデックスが古くなっても狂うのは並び順だけ
- **インデックスはなくても動く補助**: インデックスがない・embedding サーバに届かない・モデルが違うときはファイル名の順で選び、生成は止めない。そのため生成に要るものはインデックスに持たせない
- **変更の検出も `inputs` に合わせてある**: 言い方ごとの `sha256` で `inputs` の変更を検出し、その例を後ろに回して警告を出す。`output` を持たせるなら、その変更を検出する仕組みも要る

#### 含めれば速くなるか

ほぼ変わらない。呼ばれるたびの読み込みを WSL で測った値(50 回の平均、2026-12-25):

| 処理 | 時間 | 大きさ |
| --- | --- | --- |
| `load_examples()`(examples/ の 10 ファイル) | 0.36 ms | 44 KB |
| `load_index()`(インデックス) | 5.34 ms | 251 KB |

- 含めて省けるのは examples/ の読み込み(約 0.4 ms)だけで、インデックスが大きくなる分 `load_index()` は遅くなる
- 1回の生成で時間がかかるのは、生成用 LLM(LocalAI)の呼び出し(秒単位)と、入力を embedding にする HTTP 呼び出し

### knowledge/on_demand/ のファイルは RAG か?

広い意味では RAG(Retrieval-Augmented Generation)。入力に応じて知識を取り出し(retrieval)、system prompt に足して(augmentation)、生成させる(generation)という骨組みを満たす。
ただし、ふつう「RAG」と言って思い浮かべる仕組みとは違うので、そう呼ぶと誤解されやすい。

| | ふつうの RAG | Hideko の on_demand |
| --- | --- | --- |
| 知識の単位 | 文書を細かく切ったチャンク | 1つの知識 = 1ファイルを丸ごと |
| 選び方 | 知識そのものを embedding にして、ベクトル検索する | (a) keywords の文字列一致、(b) 近い変換例に人が書いた `"knowledge"` をたどる。知識ファイル自体の embedding は作らない |
| 知識の量 | 大量(数百〜数万件) | 少数(2026-12-25 時点で3件)。人が書いて管理する |
| 選ぶ件数 | 上位 k 件 | 当たったものは全部(枠に収まる範囲で) |

- on_demand のファイルは RAG の「知識源」(knowledge base)で、ファイルそのものが RAG なのではない
- 選んで足す仕組みは RAG の一種。絞って言うなら、ルールで選ぶ RAG(rule-based / keyword retrieval)や lorebook 方式
- Coco で検討中の ChromaDB を使ったベクトル RAG は、ふつうの RAG のほうに当たる。呼び分けるときは、on_demand のほうを「RAG」とだけ書かず、「keywords と変換例で選ぶ知識」のように書く
