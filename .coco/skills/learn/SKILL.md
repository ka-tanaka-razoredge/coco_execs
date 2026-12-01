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
- `/learn status`
  - URL 学習の進捗を表示
