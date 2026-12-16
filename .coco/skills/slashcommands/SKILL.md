---
name: slashcommands
description: List the slash commands defined in .coco/skills.
trigger: "/slashcommands"
handler: slashcommands
---

# Slash Commands

`handler: slashcommands` のため LLM は使わず、coco.py の `run_slashcommands_skill` が実行する。
この本文は説明用。

## 使い方

- `/slashcommands`
  - `.coco/skills` のスキル (`trigger` / `triggers` のあるもの) を、1 行に 1 スキルずつ「トリガー — description」の形で返す
  - トリガーが複数あるスキルは、カンマ区切りでまとめて 1 行にする
  - 毎回 `.coco/skills` を読み直すので、スキルを追加すれば自動で一覧に載る
