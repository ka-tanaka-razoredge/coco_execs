# 変換例 (few-shot) の仕組み

Few-shotとは、AI、特にLLM（大規模言語モデル）に対して、いくつかの具体例（Examples）を提示し、それを参考にして新しい入力を処理させる手法です。

Hideko は、自然言語の入力と、それに対応する domestic JSON の組(変換例)を LLM に見せてから、今回の入力を変換させる。
変換例は `configurations/examples/*.json` に1件1ファイルで置き、呼ばれるたびに `agent.build_messages` が会話に組み込む。

![embeddings and examples](image.png)

## 渡し方

変換例は system prompt には入れず、**user / assistant の会話のターン**として渡す。

- user の発言: 変換例の言い方(`inputs` のうち1つ)
- assistant の発言: 変換例の `output` を JSON 文字列にしたもの(日本語はそのまま)

会話全体は次の順に並ぶ。

```
system prompt (HIDEKO.md・rules/・knowledge/。on_demand/ の知識は必要なときだけ後ろに足す)
pinned の例 (user / assistant の組。ファイル名の順)
選んだ例 (user / assistant の組。遠い順 … いちばん近い例)
今回の入力 (user)
```
```
{
  "model": "llama31",
  "messages": [
    {"role": "system",    "content": "YUKARI.md + do_index.md"},   ← system prompt
    {"role": "user",      "content": "依頼文"},
    {"role": "assistant", "tool_calls": [...]},                    ← 2 回目以降
    {"role": "tool",      "content": "ツールの結果"}                ← 2 回目以降
  ],
  "temperature": 0.1,
  "max_tokens": 1000,
  "tools": [get_tweets, wiki_do, search_knowledge_on_demand の定義]
}
```

- いちばん近い例を、今回の入力の直前に置く
- 入力が空(`None`・空文字)のときは「指定なし」を今回の入力として送る。これに当たる変換例(`08-unspecified`)は pinned なので、必ず会話に入る
- on_demand の知識を足す条件は [README.md の「必要なときだけ渡す知識」](../README.md#必要なときだけ渡す知識-knowledgeon_demand) を参照

### 文字数の数え方

会話全体の文字数は上限(`HIDEKO_PROMPT_CHAR_LIMIT`、既定 16000 文字)に収める。

1. system prompt、今回の入力、入力の keywords で入る on_demand の知識を先に数える
2. pinned の例を、収まるものだけ足す(収まらない例は飛ばす)
3. ほかの例を、類似度の高い順に、収まらなくなったところまで足す

- 例1件の文字数は、会話に入れる言い方と `output` の JSON 文字列の長さの和。その例から入る on_demand の知識の分も足す
- 1 の時点で上限を超えるときは、変換例を1件も入れず、ログに警告が出る

### ログ

どの例と知識を使ったかは、呼ばれるたびにログに出る。

- `Hideko examples: [...]`: 会話に入れた変換例の id(会話の順)
- `Hideko on-demand knowledge: [...]`: system prompt に足した on_demand の知識の id

## 選び方 (embedding)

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

## 手順: 変換例を足す・直す・消すとき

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
