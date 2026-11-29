# Coco Learning Feature

Cocoに実装された学習機能です。ユーザーが明示的に情報を入力することで、Cocoが将来の対話でそれを参照できるようになります。

## 概要

この機能を使用すると、以下のようなことが可能になります：

- **ユーザー好み**: 色選択、言語設定、スタイルなど
- **ルール/ポリシー**: 仕事のやり方、判断基準など
- **新しい知識**: プロジェクト固有の情報、API仕様など
- **ドメイン知識**: 業界知識、専門用語の定義など

## 使用方法

### 1. 学習情報を保存する（APIエンドポイント）

`POST /learn` エンドポイントを使用して、学習情報を保存します。

**リクエスト例:**
```json
{
  "category": "preferences",
  "key": "color_preference",
  "content": "User prefers blue and green colors",
  "tags": ["user_preference", "colors"]
}
```

**レスポンス例:**
```json
{
  "status": "success",
  "message": "Learned 'color_preference' in category 'preferences'",
  "file_path": "/path/to/knowledge/learned/preferences.yaml"
}
```

### 2. 学習情報が自動的に使用される

保存された学習情報は、以下の場所で自動的に活用されます：

- `/ask` エンドポイントへのリクエストに対して
- LLMへのプロンプトに自動的に含められます
- より関連度の高い回答が得られます

**例:**
```json
{
  "query": "What color should I use for the logo?"
}
```

この質問に対して、LLMは保存された「blue and green colors」という好みを参考にして回答します。

## 実装詳細

### ファイル構造

学習情報はYAML形式で保存されます：

```
knowledge/
├── 00000100.yaml         （既存の知識ファイル）
├── learned/              （新規: 学習情報ディレクトリ）
│   ├── preferences.yaml
│   ├── work_habits.yaml
│   └── domain_knowledge.yaml
└── ...
```

### カテゴリ設計

| カテゴリ | 用途 | 例 |
|---------|------|-----|
| `preferences` | ユーザーの好み | 色、言語、スタイル |
| `work_habits` | 仕事のやり方 | 会議時間、コミュニケーション方法 |
| `rules` | ルール/ポリシー | 社内ルール、判断基準 |
| `domain_knowledge` | ドメイン知識 | API仕様、業界知識 |
| `personal_info` | 個人情報 | 名前、所属 |

カスタムカテゴリも使用可能です。

### YAML形式

```yaml
color_preference:
  content: "User prefers blue and green colors"
  tags: [user_preference, colors]
  learned_at: "1234567890.0"

meeting_preference:
  content: "Prefers morning meetings, usually around 9 AM"
  tags: [work_habits, schedule]
```

## APIリファレンス

### POST /learn

学習情報を保存します。

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|----------|-----|------|------|
| `category` | string | ✓ | カテゴリ名（例: "preferences"） |
| `key` | string | ✓ | 一意のキー（例: "color_preference"） |
| `content` | string | ✓ | 学習内容 |
| `tags` | array | - | タグのリスト |

**レスポンス:**

成功時:
```json
{
  "status": "success",
  "message": "Learned 'key' in category 'category'",
  "file_path": "/path/to/yaml"
}
```

失敗時:
```json
{
  "status": "error",
  "message": "Failed to save learning: ..."
}
```

## 使用例

### 例1: ユーザー好みの保存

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

### 例2: プロジェクト知識の保存

```bash
curl -X POST http://localhost:8000/learn \
  -H "Content-Type: application/json" \
  -d '{
    "category": "domain_knowledge",
    "key": "api_base_url",
    "content": "Main API endpoint: https://api.example.com/v2",
    "tags": ["api", "infrastructure"]
  }'
```

### 例3: 仕事のルールの保存

```bash
curl -X POST http://localhost:8000/learn \
  -H "Content-Type: application/json" \
  -d '{
    "category": "rules",
    "key": "code_review_process",
    "content": "All PRs must have at least 2 approvals. Changes to core APIs require 3 approvals.",
    "tags": ["workflow", "code_quality"]
  }'
```

## 内部実装

### 関数一覧

#### `save_learning(category, key, content, tags=None) -> str`
- 学習情報をYAMLファイルに保存します
- 既存のカテゴリファイルがある場合は追記します

#### `load_learned_knowledge() -> list[dict]`
- すべての学習情報を読み込みます
- LLMへの入力に含めるため、辞書のリストに変換します

#### `load_local_knowledge() -> list[dict]`
- 既存機能: ローカルのYAML知識ファイルを読み込みます

#### `retrieve_knowledge(query) -> list[dict]`
- 既存機能: クエリに基づいて関連知識を検索します
- 学習情報もここに含まれます（`rag_messages`経由）

#### `rag_messages(user_input, knowledge) -> list[dict]`
- **更新**: 学習情報を自動的に含めるようになりました
- LLMへのシステムプロンプトとユーザーメッセージを生成

## セキュリティとプライバシー

⚠️ **注意:**

- 学習情報はプレーンテキストのYAMLで保存されます
- 機密情報（パスワード、トークンなど）は保存しないでください
- ファイルシステムのパーミッションを適切に設定してください

## 今後の拡張案

- [ ] 学習情報の取得・削除API
- [ ] 学習情報の重要度/優先度設定
- [ ] 自動学習（対話履歴からの抽出）
- [ ] 学習情報のバージョン管理
- [ ] 定期的な古い学習情報の削除
- [ ] 学習情報の暗号化

## トラブルシューティング

### 学習情報が反映されない

1. YAMLファイルの形式をチェック
2. `knowledge/learned/` ディレクトリが存在するか確認
3. ファイルのパーミッションをチェック

### エラーが発生する

ログを確認してください：
```bash
# コンテナログを確認
docker logs coco-backend
```

## テスト

テストスイートは `test_learning.py` を実行してください：

```bash
python3 test_learning.py
```

すべてのテストが成功すれば、機能は正常に動作しています。
