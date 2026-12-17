---
name: knowledge
description: List the knowledge files an agent has loaded (coco by default).
trigger: "/knowledge"
handler: knowledge
---

# Knowledge

`handler: knowledge` のため LLM は使わず、coco.py の `run_knowledge_skill` が実行する。
この本文は説明用。

## 使い方

- `/knowledge [agent]`
  - その agent が読み込んだ知識ファイルを、coco_execs からの相対パスで 1 行 1 ファイルずつ返す
  - agent を省くと coco
  - 使える agent は coco.py の `KNOWLEDGE_FILE_LISTERS` にあるもの (いまは coco, shiki)。ないものを指定すると使い方を返す

## agent ごとの中身

- coco: `.coco/` から読むファイル (`COCO.md` と、スキルとして読み込んだ `skills/*/SKILL.md`)。
  呼ばれるたびに読み直すので、いまの状態。`knowledge/` (RAG) は入れない
- shiki: system prompt に入れたファイル (`SHIKI.md`, `rules/`, `knowledge/`)。
  起動時に 1 回だけ読むので、起動したときの状態 (ファイルを足しても再起動するまで載らない)
