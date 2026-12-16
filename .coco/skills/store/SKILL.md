---
name: store
description: Prepend the given text to knowledge/memory.md as a new record.
trigger: "/store"
handler: store
---

# Store

`handler: store` のため LLM は使わず、coco.py の `run_store_skill` が実行する。
この本文は説明用。仕様は `documents/specifications/00000100.md`。

## 使い方

- `/store <記録する内容>`
  - 内容を `knowledge/memory.md` の先頭に、`## <タイムスタンプ>` の見出し付きで差し込む (新しい記録が先頭)
  - 内容は複数行でもよい
  - 内容がないときは使い方を返す
- `memory.md` が上限 (環境変数 `STORE_MAX_BYTES`、既定 512 MiB) を超えたら、末尾 (古い記録) から記録単位で削除する
