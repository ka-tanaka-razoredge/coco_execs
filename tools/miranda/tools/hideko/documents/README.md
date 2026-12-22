# Hideko

自然言語を domestic JSONに変換可能な文字列 に変換して返す Miranda 配下のエージェント。

## ディレクトリ構成

| パス | 読み手 | 内容 |
| --- | --- | --- |
| `agent.py` | コード | LocalAI / LLM とのやり取りをすべて持つ(会話の組み立て、呼び出し、不正な出力のときの再生成)と、生成の流れ |
| `helpers/` | コード | `agent.py` が使う、LLM に触れない処理(設定の読み込み、JSON の取り出し、HTML の除去、disc の正規化) |
| `configurations/` | LLM | hideko のプロンプトに渡すもの一式 |
| `configurations/HIDEKO.md` | LLM | 役割と入出力の約束 |
| `configurations/knowledge/` | LLM | ドメイン知識 |
| `configurations/rules/` | LLM | 生成する JSON が守るルール |
| `documents/` | 人間 | 仕様・設計メモ・データの取得元と集計 |

## Web API として動かす

Coco / Miranda を介さず、Hideko だけを別プロセスの API サーバとして起動できる(`server.py`)。

```bash
cd coco_execs
.venv/bin/python tools/miranda/tools/hideko/server.py   # 既定は 127.0.0.1:8830
HIDEKO_HOST=0.0.0.0 HIDEKO_PORT=8830 HIDEKO_CORS_ORIGINS=http://localhost:3000 .venv/bin/python tools/miranda/tools/hideko/server.py
```

| メソッド / パス | 入力 | 出力 |
| --- | --- | --- |
| `POST /hideko` | `{"text": "<自然言語>"}` | SailingShip(`without_sb` なら disc 1つ)を整形(インデント2、日本語はそのまま)して返す。`text` が `null`・空文字(空白だけも含む)でも LLM に送り(空の代わりに「指定なし」を送る)、変換例どおり default SailingShip が返る想定。`text` キーは省略されない前提(省略すると 422)。LocalAI の失敗なら 502(`{"detail": "..."}`) |
| `GET /health` | なし | `{"status": "ok"}` |

- `HIDEKO_CORS_ORIGINS`: ブラウザ(SailingShip)から呼ぶときに許可するオリジン。カンマ区切りで指定し、未指定なら CORS ヘッダを付けない
- LocalAI の設定(`LOCALAI_URL`, `HIDEKO_MODEL` など)は CLI と同じ
- 公開範囲は Tailscale の ACL で 157.7.196.174 に限る。アプリ側では送信元 IP を絞らない

### 規約: CLI は server.py に追従する

`server.py`(Web API)が正。CLI(`__main__.py`)の振る舞いは `server.py` に合わせる。

- 対象: 入力の扱い(`null`・空文字の扱いなど)、出力の形と整形(インデント2、日本語はそのまま)、失敗の扱い(API の 400 / 502 に当たるものは、CLI では標準エラーに理由を出して終了コード 1)
- `server.py` の振る舞いを変えたら、同じ変更で `__main__.py` とテスト(`tests/test_hideko.py` の `HidekoCliTests`)も合わせる
- CLI だけを先に変えない。CLI に必要な変更は、まず `server.py` に入れる

## ドメイン知識の置き場所

ドメイン知識は `configurations/knowledge/` に書く。
対象は、出力スキーマ、用語集(同義語やコード値の対応)、変換例(few-shot)など、LLM に渡す知識すべて。

`documents/` は人間向けの文書の置き場所なので、ここに書いた内容は LLM には渡らない。

### ファイル形式

`configurations/knowledge/` のファイル形式は自由(Miranda の `configurations/knowledge/` と違い、`.yaml` に限らない)。
推奨する形式は次のとおり。

| 内容 | 形式 | 理由 |
| --- | --- | --- |
| 出力スキーマ | `.json`(JSON Schema) | `jsonschema` でそのまま出力の検証に使える |
| 用語集・コード値の対応 | `.yaml` | 構造化しやすく、コメントも書ける |
| 変換例(few-shot) | `.yaml` | 入力と出力の組を並べやすい |
| 背景説明・判断基準などの文章 | `.md` | 自由な文章を書くのに向いている |

## memo

  - hooks/disc_factory.tsを渡せば即座に理解できるのでは?
