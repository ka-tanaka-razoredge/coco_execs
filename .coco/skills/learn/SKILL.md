---
name: learn
description: Save information to knowledge/learned/<category>.yaml so Coco can refer to it when answering.
trigger: "/learn"
handler: learn
---

# Learn

`handler: learn` のため LLM は使わず、coco.py の `run_learn_skill` が実行する。
この本文は説明用。

## 使い方

- `/learn <category> <key> <内容>`
  - `<category>`, `<key>` は文字・数字・`_` のみ
  - 内容の末尾に `#tags: a, b` を付けるとタグとして保存
  - 同じ `<category>` と `<key>` で再度保存すると上書き
- `/learn url <category> <key> <PDFのURL>`
  - PDF をバックグラウンドで読み込み (テキストのないページは OCR)、約550文字ずつ保存
- `/learn file <category> <key> <PDFのパス>`
  - ローカルの PDF を読み込む。`url` と同じ処理。パスに空白があってもよい
  - 読めるのは `/var/tmp` と `coco_execs/uploads/` の中だけ (環境変数 `LEARN_FILE_ALLOWED_DIRS` で変更可、`:` 区切り)
- `/learn status`
  - URL・ファイル学習の進捗を表示

PDF の学習 (`url` / `file`) では、YAML に加えて OCR 結果をそのまま `knowledge/learned/<category>_<key>.md` に書き出す (誤字は未修正)。
この `.md` には `<!-- coco:learn-ocr -->` が入っており、同じ内容は YAML から読むので RAG では読み飛ばす。

## RAG と `.md`

`knowledge/learned/*.md` (手で置いた学習ノートなど) も RAG で読む。見出しごとに区切り、約550文字のパッセージにする。
