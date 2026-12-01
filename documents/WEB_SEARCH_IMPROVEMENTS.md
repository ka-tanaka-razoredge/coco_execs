# Web Search Improvement Guide

## 概要

Cocoの `web_search` ツールを複数の検索エンジン対応に改善しました。

### 改善点

| 項目 | 改善前 | 改善後 |
|------|--------|--------|
| **検索エンジン** | DuckDuckGo のみ | Google / Bing / DuckDuckGo |
| **障害対応** | 単一エンジン障害で検索失敗 | 自動フォールバック |
| **結果品質** | 位置順 | エンジン信頼度 + 位置スコア |
| **重複排除** | なし | URL ベース (大文字小文字区別なし) |
| **エラーハンドリング** | 基本的 | 詳細なログ・フォールバック |

## セットアップ

### 1. ファイルを置き換え

```bash
# 古いファイルを保存（バックアップ）
cp coco_execs/tools/web_search.py coco_execs/tools/web_search.py.bak

# 新しいファイルに置き換え
# web_search_improved.py の内容を web_search.py に置き換えるか、
# またはインポートを変更
```

### 2. 環境変数を設定（オプション・無料枠で十分）

追加の検索エンジンを有効化するには、`.env` に以下を追加します：

#### Google Custom Search（無料: 100クエリ/日）

```bash
# Google Custom Search APIキーを取得
# https://console.cloud.google.com/apis/credentials

GOOGLE_API_KEY=your_google_api_key
GOOGLE_CSE_ID=your_custom_search_engine_id
```

**無料枠について：**
- 100クエリ/日の無料枠
- Cocoで月100クエリ程度なら完全無料で利用可能
- 超過時のみ月$5~の費用が発生

#### Bing Search API（無料: 1,000クエリ/月）

```bash
# Bing Search API キーを取得
# https://portal.azure.com/

BING_API_KEY=your_bing_api_key
```

**無料枠について：**
- 1,000クエリ/月の無料枠
- Cocoで月100クエリ程度なら完全無料で利用可能
- 超過時のみ月$1~の費用が発生

### 3. 依存パッケージの確認

```bash
pip install -r requirements.txt
# すでにインストール済みなら追加パッケージは不要
```

## 使用方法

### 基本的な使用（後方互換性）

```python
from tools.web_search_improved import search_web

result = search_web("Python 2024", max_results=5)

# 結果例：
# {
#   "results": [
#     {
#       "title": "...",
#       "href": "https://...",
#       "body": "..."
#     },
#     ...
#   ]
# }
```

### 詳細な制御

```python
from tools.web_search_improved import get_search_engine

engine = get_search_engine()

# 特定のエンジンのみを使用
result = engine.search("query", engines=["google", "bing"])

# Google を優先し、失敗時に Bing にフォールバック
result = engine.search("query", engines=["google", "bing", "duckduckgo"])

print(f"使用エンジン: {result['engines_used']}")
print(f"取得結果数: {result['count']}")
```

## coco.py との統合

### 方法 1: 自動置き換え（推奨）

[`web_search_improved.py`](./tools/web_search_improved.py) の内容をそのまま [`web_search.py`](./tools/web_search.py) に上書きします。

```python
# coco.py 側は変更なし - 完全な後方互換性
"web_search": lambda args: search_web(args["query"]),
```

### 方法 2: 段階的な移行

```python
# coco.py
from tools.web_search_improved import search_web as search_web_improved
from tools.web_search import search_web as search_web_legacy

# 一時的に両方を試す
def search_web_hybrid(query):
    try:
        return search_web_improved(query)
    except Exception:
        return search_web_legacy(query)

TOOL_HANDLERS = {
    # ...
    "web_search": lambda args: search_web_hybrid(args["query"]),
}
```

## テスト方法

```bash
# テストスイートを実行
python -m pytest tools/test_web_search_improved.py -v

# または unittest を使用
python -m unittest tools.test_web_search_improved -v
```

## トラブルシューティング

### "All search engines failed" エラー

**原因：** すべての検索エンジンが失敗

**対策：**
1. ネットワーク接続を確認
2. API キーが設定されているか確認 (`echo $GOOGLE_API_KEY` など)
3. DuckDuckGo が動作しているか確認 (常に利用可能なはず)
4. ログで詳細エラーを確認: `logger.warning()` の出力

### 特定のエンジンが機能しない

**Google Custom Search**
- API キーと Custom Search Engine ID の確認
- 日次クエリ制限に達していないか確認 (無料枠は 100 クエリ/日)

**Bing Search**
- API キーの有効性を確認
- 利用可能な地域・言語設定を確認

### パフォーマンスが低い

**対策：**
1. 不要なエンジンを除外: `engines=["duckduckgo", "bing"]`
2. `max_results` を削減: `max_results=3`
3. タイムアウト値を調整: `TIMEOUT = 5` (秒)

## パフォーマンス特性

| エンジン | 応答時間 | 精度 | 安定性 |
|---------|---------|------|--------|
| DuckDuckGo | ~2-4s | 中 | 高 ✓ |
| Google | ~1-3s | 高 ✓ | 中 (API制限) |
| Bing | ~2-5s | 中 | 中 |

**推奨設定：**
```python
# 高速・安定性重視
engines=["duckduckgo"]

# バランス型
engines=["duckduckgo", "bing"]

# 精度重視 (API キー必要)
engines=["google", "bing", "duckduckgo"]
```

## ロギング

すべての検索試行はログに記録されます。詳細確認：

```python
import logging
logging.basicConfig(level=logging.DEBUG)

# 以下が出力されます：
# - 利用可能エンジン
# - 各エンジンの検索試行結果
# - エラーと警告
```

## セキュリティ考慮事項

1. **API キーの管理**
   - `.env` ファイルは Git から除外 (`.gitignore` 確認)
   - 本番環境では環境変数から読み込み
   - 定期的にキーをローテーション

2. **クエリのサニタイズ**
   - LLM 生成クエリの検証は既存のコードで行われている
   - 信頼できるソースからのクエリのみ使用

3. **レート制限**
   - 各エンジンは独立したレート制限あり
   - 大量クエリが必要な場合は事前通知が必要

## 拡張ガイド

### 新しいエンジンを追加する

```python
def _search_newengine(self, query: str, max_results: int = 5) -> Dict[str, Any]:
    """Search using NewEngine."""
    try:
        # 実装...
        return {
            "engine": "newengine",
            "success": True,
            "results": [...],
            "count": len(...)
        }
    except Exception as e:
        return {
            "engine": "newengine",
            "success": False,
            "error": str(e),
            "results": []
        }

# search() メソッドに対応を追加
if engine == "newengine":
    result = self._search_newengine(query, max_results)

# 重み付けを調整
ENGINE_WEIGHTS["newengine"] = 0.9
```

### キャッシング機能を追加（オプション）

```python
from functools import lru_cache
from datetime import datetime, timedelta

class CachedMultiEngineWebSearch(MultiEngineWebSearch):
    def __init__(self, cache_ttl_seconds=3600):
        super().__init__()
        self.cache_ttl = cache_ttl_seconds
        self._cache = {}
    
    def search(self, query, max_results=5, engines=None, use_cache=True):
        cache_key = (query, max_results, tuple(engines or []))
        
        if use_cache and cache_key in self._cache:
            cached_time, cached_result = self._cache[cache_key]
            if datetime.now() - cached_time < timedelta(seconds=self.cache_ttl):
                return cached_result
        
        result = super().search(query, max_results, engines)
        self._cache[cache_key] = (datetime.now(), result)
        return result
```

## まとめ

✅ **改善完了：** 複数エンジン対応で robustness と精度が向上
✅ **後方互換性：** 既存コードへの変更が最小限
✅ **拡張性：** 新規エンジン追加が容易

**次のステップ：**
1. `.env` に Google/Bing API キー設定（オプション）
2. 本番環境でテスト実行
3. ログを監視して動作確認
4. 必要に応じてエンジン設定を調整
