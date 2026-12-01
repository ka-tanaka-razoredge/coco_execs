# Coco Learning Feature - Implementation Summary

## 実装内容

Cocoに**学習機能**を実装しました。ユーザーが明示的に情報を入力することで、Cocoが将来の対話でそれを参考にできるようになります。

## 追加されたコンポーネント

### 1. **Pydantic モデル** (行 703-707)
```python
class LearnRequest(BaseModel):
    category: str
    key: str
    content: str
    tags: list[str] | None = None
```
学習情報を保存する際のリクエスト形式を定義します。

### 2. **save_learning() 関数** (行 124-152)
- 学習情報をYAML形式で保存
- カテゴリ別にファイルを管理（例: `knowledge/learned/preferences.yaml`）
- 既存データへの追記に対応

**署名:**
```python
save_learning(category: str, key: str, content: str, tags: list[str] | None = None) -> str
```

### 3. **load_learned_knowledge() 関数** (行 155-184)
- `knowledge/learned/` ディレクトリから学習情報をすべて読み込む
- LLMへの入力として使用できる辞書リストに変換

**署名:**
```python
load_learned_knowledge() -> list[dict]
```

### 4. **API エンドポイント: POST /learn** (行 1224-1239)
```python
@app.post("/learn")
def learn(req: LearnRequest):
    # 学習情報をYAMLファイルに保存し、結果をJSON で返す
```

**リクエスト:**
```json
{
  "category": "preferences",
  "key": "color_preference",
  "content": "User prefers blue and green colors",
  "tags": ["user_preference", "colors"]
}
```

**レスポンス:**
```json
{
  "status": "success",
  "message": "Learned 'color_preference' in category 'preferences'",
  "file_path": "/path/to/knowledge/learned/preferences.yaml"
}
```

### 5. **rag_messages() の更新** (行 1182-1200)
既存の `rag_messages()` 関数を更新し、自動的に学習情報を含めるようにしました：

```python
def rag_messages(user_input: str, knowledge: list[dict]) -> list[dict]:
    # Include learned information in knowledge context
    learned_docs = load_learned_knowledge()
    all_knowledge = knowledge + learned_docs
    # ... rest of function
```

## ファイル構造

```
knowledge/
├── 00000100.yaml         （既存の知識ファイル）
├── learned/              ← 新規: 学習情報ディレクトリ
│   ├── preferences.yaml
│   ├── work_habits.yaml
│   └── domain_knowledge.yaml
└── ...
```

## 使用例

### 1. ユーザー好みの保存
```bash
curl -X POST http://localhost:8000/learn \
  -H "Content-Type: application/json" \
  -d '{
    "category": "preferences",
    "key": "language",
    "content": "Prefer communicating in Japanese (日本語)",
    "tags": ["language", "communication"]
  }'
```

### 2. 質問でそれを活用
```bash
curl -X POST http://localhost:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "What language should I use?"}'
```

LLMは保存された「日本語」という好みを参照して回答します。

## テスト

```bash
python3 test_learning.py
```

テストが成功することを確認：
```
✓ All tests passed!
```

## 機能特性

| 特性 | 説明 |
|------|------|
| **保存方式** | YAML形式（プレーンテキスト） |
| **カテゴリ** | 任意のカテゴリ名を使用可能 |
| **タグ** | オプション（検索時に活用可能） |
| **統合** | `/ask` エンドポイントに自動統合 |
| **スケーラビリティ** | 複数カテゴリ、複数キーに対応 |

## セキュリティに関する注意

⚠️ **警告:** 
- 機密情報（パスワード、API キー）は保存しないでください
- ファイルシステムのパーミッションを適切に設定してください
- 生本番環境では暗号化を検討してください

## 今後の拡張可能性

- [ ] 学習情報の取得・削除API (`GET /learn`, `DELETE /learn`)
- [ ] 学習情報の重要度/優先度設定
- [ ] 自動学習（対話履歴からの抽出）
- [ ] 学習情報の検索API
- [ ] 学習情報の暗号化保存

---

**実装完了日:** 2026年11月29日
**テスト状態:** ✓ すべてのテストが成功
