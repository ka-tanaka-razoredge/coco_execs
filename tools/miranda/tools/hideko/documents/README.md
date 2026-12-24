# Hideko

自然言語を domestic JSONに変換可能な文字列 に変換して返す Miranda 配下のエージェント。

## ディレクトリ構成

| パス | 読み手 | 内容 |
| --- | --- | --- |
| `agent.py` | コード | LocalAI / LLM とのやり取りをすべて持つ(会話の組み立て、呼び出し、不正な出力のときの再生成)と、生成の流れ |
| `helpers/` | コード | `agent.py` が使う、LLM に触れない処理(設定の読み込み、JSON の取り出し、HTML の除去、disc の正規化) |
| `configurations/` | LLM | hideko のプロンプトに渡すもの一式 |
| `configurations/HIDEKO.md` | LLM | 役割と入出力の約束 |
| `configurations/knowledge/` | LLM | ドメイン知識(すべて system prompt に入る) |
| `configurations/examples/` | LLM | 変換例(few-shot)。system prompt ではなく会話として渡す。「変換例の選び方」を参照 |
| `configurations/rules/` | LLM | 生成する JSON が守るルール |
| `documents/` | 人間 | 仕様・設計メモ・データの取得元と集計 |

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

## 変換例の選び方 (embedding)

変換例は `configurations/examples/*.json` に1件1ファイルで置く(`inputs` / `output`、必要なら `"pinned": true`)。
LLM に渡す変換例は、文字数の上限(`HIDEKO_PROMPT_CHAR_LIMIT`)に収まる分だけ、次の順に選ぶ。

1. `pinned` の例(`create`・`指定なし`): 入力が何でも渡す
2. ほかの例: 入力との embedding の類似度が高い順。会話の中では、いちばん近い例を入力の直前に置く

`inputs` は同じ出力になる言い方の配列(例: `["Inheritance", "継承"]`)。まとめて1回で渡す入力ではなく、言い方の候補。
配列の例は言い方ごとに embedding を持ち、その例の類似度は入力にいちばん近い言い方の値とする。
会話にはその言い方を1つだけ入れる(文字数もその言い方で数える)。
並べ替えられないときと `pinned` の例は、先頭の言い方を入れる。

embedding は `~/chroma/embedding_server_for_coco.py`(`127.0.0.1:8840`、BGE-M3)に任せる。変換例の embedding は `indexes/examples.embeddings.json` に保存してある(git の対象外)。

- インデックスは自動では作り直さない。変換例を変えたら下の手順で作り直す
- 作り直すまで、足した例や `inputs` に言い方を足した・変えた例は類似度の付いた例の後ろに回り、ログに警告が出る
- インデックスがない・embedding サーバに届かない・モデルが違うときは、ファイル名の順で選ぶ(生成は止めない)
- 環境変数: `HIDEKO_EMBEDDING_URL`(既定 `http://127.0.0.1:8840/v1/embeddings`)、`HIDEKO_EMBEDDING_MODEL`(既定 `bge-m3`)、`HIDEKO_EMBEDDING_TIMEOUT`(既定 5 秒)

### 手順: 変換例を足す・直す・消すとき

1. `configurations/examples/` のファイルを足す・直す・消す
   - 1件1ファイル。ファイル名は `NN-名前.json`(例: `12-xxx.json`)。ファイル名の順が既定の順で、ファイル名(拡張子なし)が id になる
   - 中身は `{"inputs": ["..."], "output": {"discs": [...]}}`。`inputs` は文字列の配列(1つでも配列。言い換えは同じ配列に足すので、ファイルを分けずに済む)。`inputs` がない・配列でない例は警告を出して読み飛ばす(旧キー `input` は読まない)。`output.discs` は disc 1つ(通常は Foundation 1つ、`without_sb` の例は disc 1つ)
   - 入力が何でも必ず渡したい例だけ `"pinned": true` を付ける(今は `create`・`指定なし`)
2. embedding サーバが動いているか確かめる。動いていなければ起動する(初回以外は数十秒で `"status": "ok"` になる)
   ```bash
   curl -s http://127.0.0.1:8840/health
   cd ~/chroma && .venv/bin/python embedding_server_for_coco.py   # 動いていなければ
   ```
   - バックグラウンドでの起動・停止(`nohup` / `pkill`)とログの場所は `~/chroma/README.md` の「Embedding server for Coco」を参照
3. インデックスを作り直す(coco_execs から)。`N examples (M inputs) indexed with bge-m3 -> …` と出れば成功(M は言い方の総数)
   ```bash
   .venv/bin/python tools/miranda/tools/hideko/build_example_index.py
   ```
   - 生成されるのは `tools/miranda/tools/hideko/indexes/examples.embeddings.json`(`indexes/` がなければ作る)。毎回すべての変換例から作り直して上書きする
   - 中身は `{"model": "bge-m3", "items": [{"id", "inputs": [{"sha256", "embedding"}, …]}, …]}`(`id` はファイル名、`inputs` は言い方ごと。`sha256` は言い方のハッシュ、`embedding` は 1024 次元)
   - embedding サーバが止まっていると失敗する(標準エラーに理由、終了コード 1)。ファイルを書くのは embedding がすべて返った後なので、失敗しても既存のインデックスはそのまま残る
   - 作り直しが要るのは、例を足したとき・消したとき・`inputs` を変えたとき。`output` や `pinned` だけを変えたときは要らない(インデックスは `inputs` だけから作る)
   - 消した例がインデックスに残っていても害はない(使われないだけ)が、作り直して消しておく
4. テストを流す(coco_execs から)。変換例の形(`output` の形、正規化しても位置が変わらないこと)を確かめるテストがある
   ```bash
   .venv/bin/python -m unittest tests.test_hideko
   ```
   - 正規化で位置が変わる形をわざと書いた例(Inheritance のように Cable を含む例)は、位置の確認から外してある。別の理由で外したい例ができたら、`test_examples_are_chat_turns_in_default_shape` を直す
5. 文字数の上限に収まっているか見る。入力を変えて何度か試し、足した例が近い入力のときに入るかを確かめる
   ```bash
   .venv/bin/python -c "from tools.miranda.tools.hideko import agent as h; m = h.build_messages('試したい入力'); print(sum(len(x['content']) for x in m), [x['content'][:16] for x in m[1:-1:2]])"
   ```
   - 上限(既定 16000 文字)に収まらない例は、類似度の低いものから落ちる。pinned の例は先に入るので、pinned を増やすとほかの例が入る余地が減る

## ドメイン知識の置き場所

ドメイン知識は `configurations/knowledge/` に書く。
対象は、出力スキーマ、用語集(同義語やコード値の対応)など。`knowledge/` の下のファイルはすべて system prompt に入る。
変換例(few-shot)は `knowledge/` ではなく `configurations/examples/` に置く(下の「変換例の選び方」を参照)。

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
