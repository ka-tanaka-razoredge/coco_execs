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

- `/tools <tool>[, <tool>...] <依頼文>` (`/tools:` でもよい)
  - 例: `/tools web_search 今日の東京の天気`
  - 例: `/tools web_search, run_shell 最新の Python のバージョンを調べて、手元の python3 と比べて`
  - ツール名は英数字・`_`・`.`・`-` のみ。カンマの前後の空白はあってもよい
  - ツール名の後の最初の空白 (または改行) から先が依頼文

## 動作

- LLM に渡すツールを、指定したものだけに絞る。システムプロンプトでも「指定ツールを使って答える」よう指示する
- 最初の応答でツールを呼ばなかったときは、1 回だけ呼ぶよう促して再試行する
- 指定外のツールを呼ぼうとしたときは実行せず、エラーを LLM に返して指定ツールでやり直させる
- 最大 `TOOLS_COMMAND_MAX_STEPS` 回までツールを実行する
- DAZ のツールを呼んだら DAZ の処理 (シーン変更はユーザー確認あり) に引き継ぐ
- `generate_image` はふだんと同じくバックグラウンドで生成する
- 存在しないツール名を指定したときは LLM を呼ばず、使えるツール名の一覧を返す
- ツール名を指定しなかったとき (`/tools` だけ、または `/tools 今日の天気` のように依頼文だけ) も LLM を呼ばず、使い方と使えるツール名の一覧を返す
- `/toolsx` のように `/tools` の直後が空白・`:`・行末でない入力は、このコマンドとして扱わない
