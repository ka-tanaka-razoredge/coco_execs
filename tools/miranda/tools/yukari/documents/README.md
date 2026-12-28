## knowledge_on_demand の検索 (RAG)

`configurations/knowledge_on_demand/` の下の `*.md` 全部(サブフォルダも)を、語で探してパッセージを返す。ツール名は `search_knowledge_on_demand`(`tools/rag.py`)。
ファイル全文はプロンプトに入れず、見つかった節だけを LLM に渡す(全文を毎回入れる `configurations/knowledge/` との違い)。

- 探す対象は、ファイルを置くだけで増える(コードの変更・再起動は要らない)。見出し(`#`)ごとに区切るので、見出しを付けて書く
- パッセージの `[<page id> / <見出し>]` の page id は、ファイル名から `.md` を除いたもの(フォルダ名は付けない)
- Do の Wiki の実例集(`catalog.sport`, `catalog.hand`, `catalog.form.index`, `catalog.www2w`)の写しは `catalogs/` に置く(下の「写しの取り込み」)
- 用語の意味などのメモは、`dictionary.md` のように直下に置いてよい

### 写しの取り込み

Wiki はほとんど更新されないので、写しを持つ。取り込み直すときは次を実行する(`WIKI_DO_USER` / `WIKI_DO_PASSWORD` が要る)。

```bash
cd coco_execs
.venv/bin/python -m tools.miranda.tools.yukari.import_rag              # RAG_PAGES の 4 ページ
.venv/bin/python -m tools.miranda.tools.yukari.import_rag catalog.hand # ページを指定
```

- 保存先は `configurations/knowledge_on_demand/catalogs/<page id>.md`(git の対象外。`.gitignore` の `knowledge_on_demand`)
- DokuWiki の見出しは Markdown にする(`====== 見出し ======` が `#`、`== 見出し ==` が `#####`)。`<style>` と `<script>` は中身ごと、ほかの HTML タグはタグだけ外す
- 空のページ・ないページはエラーにし、保存しない。ファイルは一時ファイルに書いてから置き換える
- 実行すると、ページごとのパッセージ数を表示する
- 取り込むページを増やすときは `tools/rag.py` の `RAG_PAGES` と、`SEARCH_KNOWLEDGE_ON_DEMAND_TOOL_SPEC` の説明・`configurations/YUKARI.md` のページ名を合わせる

### 区切り

- 見出しごとに、約 550 文字(`PASSAGE_CHARS`。Coco の `LEARN_CHUNK_CHARS` と同じ)のパッセージに分ける
- 各パッセージの先頭に `[<page id> / <見出し>] ` を付ける。見出しは近いほうから 2 つまで(`HEADING_DEPTH`)。「.」だけの見出しは数えない
- 写しのファイルは更新時刻でキャッシュし、変わったときだけ区切り直す(取り込み直しても再起動は要らない)

### 検索

1. 検索語を作る: 英数字は語ごと、日本語は 2 文字ずつ(Coco の `_search_terms` と同じ区切り方)。ただし、ひらがなだけの 2 文字(「ください」の「くだ」など)と英語のよくある語(`show`, `example` など)は除く。長いパッセージに多く当たり、関係のない節を上位にするため
2. 点を付ける: 語の出てくる回数 × その語の珍しさ(`log(1 + 全パッセージ数 / その語を含むパッセージ数)`)の合計。「実例」のように多くのパッセージに出る語は軽く、`smash` のように少ないものに出る語は重くなる
3. 点の高い順に最大 4 件(`RESULT_LIMIT`)返す。1 位の点の半分に届かないものは返さない(返すと、聞かれていない節の話まで答えに書く)
4. 1 件も当たらなければ「knowledge_on_demand には見つかりません。wiki_do の action=search で探してください。」を返す

embedding は使っていない(語の一致だけ)。

### 呼ばれ方

- **先読み**: 依頼文に `catalog`・`実例`・`例`・`見繕`・`選` があれば(`CATALOG_REQUEST_PATTERN`)、LLM を呼ぶ前にコードが `search_knowledge_on_demand` を実行し、LLM が呼んだのと同じ形(assistant の tool_calls と tool の結果)で会話に入れる。LLM が呼べる回数(`MAX_STEPS`)は減らさない
  - 検索語は依頼文から符帳(`#wiki_do` など)と用語集が添えた言い換え(「（見繕う: …）」)を除いたもの
  - 見つからない・失敗したときは入れない(LLM に `wiki_do` などで探させる)
  - ツール説明や `YUKARI.md` で指示しても、llama31 は Sport や Form の依頼で `wiki_do` を選んだため、この形にしている(実機で確認)
- **LLM が呼ぶ**: 先読みしなかった依頼でも、LLM はツールとして呼べる。`YUKARI.md` で、実例の依頼では `wiki_do` より先に呼ぶよう指示している
- **`/tools yukari #wiki_do ...`**: ツールを `wiki_do` に絞ったときも、その写しを探す `search_knowledge_on_demand` は一緒に渡す(`TOOLS_USED_WITH`)
- 結果の波かっこは、Wiki の本文と同じく全角にしてから LLM に見せる(`soften_braces`。Redmine #574)
