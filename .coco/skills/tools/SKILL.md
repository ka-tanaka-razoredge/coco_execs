---
name: tools
description: Answer using only the tool(s) the user names, comma-separated, after "/tools".
trigger: "/tools"
handler: tools
---

# Tools

`handler: tools` のため、coco.py の `run_tools_skill` が実行する。
この本文は説明用。

## 使い方

- `/tools <tool>[, <tool>...] <依頼文>`
  - 例: `/tools web_search 今日の東京の天気`
  - 例: `/tools web_search, run_shell 最新の Python のバージョンを調べて、手元の python3 と比べて`
  - ツール名は英数字・`_`・`.`・`-` のみ。カンマの前後の空白はあってもよい
  - ツール名の後の最初の空白 (または改行) から先が依頼文

## 動作

- LLM に渡すツールを、指定したものだけに絞る。システムプロンプトでも「指定ツールを使って答える」よう指示する
- 最初の応答でツールを呼ばなかったときは、1 回だけ呼ぶよう促して再試行する
- 指定外のツールを呼ぼうとしたときは実行せず、エラーを LLM に返して指定ツールでやり直させる
- 最大 `TOOLS_COMMAND_MAX_STEPS` 回までツールを実行する
- `daz` (DAZ agent) を呼んだら、依頼文をそのまま DAZ agent に渡し、その答え (シーン変更の確認画面を含む) をそのまま返す。`/tools daz <依頼文>` だけのとき (`/tools shiki <依頼文>` も同じ) は、Coco のプロンプトで LLM を呼ぶ段を省く
- `generate_image` はふだんと同じくバックグラウンドで生成する
- 存在しないツール名を指定したときは LLM を呼ばず、使えるツール名の一覧を返す
- ツール名を指定しなかったとき (`/tools` だけ、または `/tools 今日の天気` のように依頼文だけ) も LLM を呼ばず、使い方と使えるツール名の一覧を返す
- `/toolsx` や `/tools:` のように `/tools` の直後が空白・行末でない入力は、このコマンドとして扱わない

## Miranda 直属の agent を指定したとき (Routing)

指定したツールがすべて Miranda 直属の agent (`hideko`, `andy`, `yukari`) のときは、Coco のプロンプトで LLM を呼ばず、コードで担当を振り分ける (Anthropic "Building effective agents" の Routing。Workflow)。`/tools miranda, yukari ...` のように `miranda` を併記しても、`miranda` を外して同じ Routing にする (`miranda` だけのときは従来どおり Miranda に依頼文を渡す)。

- 符帳: 依頼文の中でツール名の前に `#` を付ける (`#generate_discs`, `#query_razor_edge`, `#get_tweets`, `#wiki_do`, `#search_knowledge_on_demand`)
  - 例: `/tools yukari #get_tweets 大谷のツイートを探して`
  - 例: `/tools andy, yukari #query_razor_edge sailing_ships の件数と、#wiki_do Do の手順ページ`
- 符帳のツールを持つ agent が担当。照合するのは指定した agent のツールだけ
- 符帳はツールの指定でもある。agent の LLM 呼び出しには符帳で指定したツールだけを渡す (`#wiki_do` なら Yukari は `get_tweets` を使えない。ただし `#wiki_do` では、knowledge_on_demand (Wiki の実例集の写しなど) を探す `search_knowledge_on_demand` も使える。いまツールを絞れるのは Yukari だけで、Andy・Hideko はツールが1つなので同じ)
- 複数の agent が当たったら、`/tools` に書いた順に呼ぶ。各 agent には依頼文をそのまま (`#` も付けたまま) 渡し、答えを「Andy: …」のように並べて返す
- どの符帳もないとき (`#` のないツール名や「ツイート」のような自然な言い方だけのときも) は、指定した agent だけをツールとして渡した Miranda の LLM 呼び出しに任せる
- 各 agent のツールは `list_miranda_tools(agent)` の一覧と同じ (Hideko: `generate_discs`、Andy: `query_razor_edge`、Yukari: `get_tweets`, `wiki_do`, `search_knowledge_on_demand`)

## Sitri (`/tools sitri <依頼文>`)

Sitri を使えるのは `/tools sitri <依頼文>` (sitri だけを指定) のときだけ。Coco の LLM が sitri を選んだときや、`/tools sitri, web_search ...` のようにほかのツールと併記したときは、Sitri の LLM を呼ばず「`/tools sitri <依頼>` と指定してください」という案内を返す。

- 符帳なし: `configurations/KNOWLEDGE_MODE.md` + `configurations/knowledge/` だけを渡し、ツールなしで LLM を 1 回呼んで答える。Database pc は調べない。knowledge に無ければ「knowledge にありません」と答える
  - 例: `/tools sitri りんごはどこ?`
- 符帳 `#query_pc` あり: `SITRI.md` + `rules/` + `knowledge/` を渡し、`query_pc` で Database pc を調べる ReAct で答える
  - 例: `/tools sitri #query_pc PC の一覧`

## Kyoko と Nabiki (`/tools kyoko <依頼文>`, `/tools nabiki <依頼文>`)

- `/tools kyoko <依頼文>`: Coco のプロンプトで LLM を呼ばず、依頼文をそのまま Kyoko に渡す。Kyoko は `query_real_map` で Database real_map を調べるか、財務の質問なら配下の Nabiki に聞いて答える
  - 例: `/tools kyoko タグの一覧`
- `/tools nabiki <依頼文>`: Kyoko を通さず、依頼文をそのまま Nabiki (財務) に渡す。Nabiki はいまツールを持たず、knowledge (Order Book の URL など) から答える
  - 例: `/tools nabiki ドル円の Order Book`
- Nabiki は Coco の LLM 呼び出しには渡さない。`/tools` の一覧では孫以下の agent の段 (Miranda 直属の agent の後) に出る

## Shiki と Rachael (`/tools shiki <依頼文>`, `/tools rachael <依頼文>`)

- `/tools shiki <依頼文>`: Coco のプロンプトで LLM を呼ばず、依頼文をそのまま Shiki に渡す。AI Agent System についての質問なら、Shiki は配下の Rachael に聞き、その答えをそのまま返す
- `/tools rachael <依頼文>`: Shiki を通さず、依頼文をそのまま Rachael (AI Agent System の知見) に渡す。Rachael は wiki_it の `ai_agent.index` と、そこからリンクされたページ (1 段だけ)、貼られた文字のメディアを読んで答える
  - 例: `/tools rachael Agent Instructions File とは?`
- Rachael は Coco の LLM 呼び出しには渡さない。`/tools` の一覧では孫以下の agent の段 (Nabiki の後) に出る
