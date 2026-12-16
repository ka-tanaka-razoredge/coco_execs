# Coco

このfileはcoco.pyには読み込まれません．

## 位置付け

- `coco.py` は **AI Agent Host**（エージェントの実行基盤）です。正確には **LLM Client 兼 Agent Host / Harness** にあたります。
- LocalAI / llama は **Inference Server**（エージェント側から見ると **LLM Provider**）です。

| 層 | 担当 |
| --- | --- |
| Inference Infrastructure（Inference Server / LLM Provider） | LocalAI（`LOCALAI_URL`、既定 `http://localhost:8823/v1/chat/completions`）と `llama31`、画像用の `COCO_VISION_MODEL` |
| LLM Client / Agent Host | Coco（`coco_execs`、本体は `coco.py`） |
| フロントエンド | `coco_facade`（Next.js） |

- 推論は外部に任せています。`coco.py` / `tools/daz/compare.py` は OpenAI 互換 API に HTTP でリクエストを送るだけで、LLM を読み込んだり推論を実行したりしません。
- エージェントとしての機能は、ツール呼び出し（Miranda, Daz, Trix, Sitri）、記憶（`/store`）、学習と PDF のパッセージ検索（`/learn`）です。
- `tools/daz/pose_fit.py` は MediaPipe の姿勢推定モデルを Coco の中で直接実行します。これは LLM ではないため、上の分類には影響しません。

### Copilot / Claude Code との対応

Coco は Copilot / Claude Code と同じ「クライアント兼エージェント」の側にあたります。LocalAI は、それらが使う提供元の推論サービスと同じ役割です。

| LocalAI 側 | Copilot / Claude Code 側で相当するもの |
| --- | --- |
| LocalAI | Managed / Hosted Inference Service |
| LocalAI Inference Engine（バックエンド。llama.cpp など） | Provider's Inference Engine / Runtime |
| LocalAI API Server（`/v1/chat/completions`） | Provider's Inference API / Endpoint |
| LocalAI がロードするモデル（`llama31` など） | Provider がホストしているモデル |
| Coco | Copilot / Claude Code |

注: 対応しているのは役割だけです。LocalAI は自分たちで運用するもの（self-hosted）で、提供元が運用する managed サービスではありません。

## tools

### DAZ Studio

DAZ のツール定義・実行処理は `tools/daz/agent.py` にあります。
DAZ の知識は `tools/daz/knowledge/` 内の YAML として管理し、Coco の知識検索で参照します。
Windows の DAZ Studio 上で DazScript Server を `127.0.0.1:18812` に起動し、
認証トークンを Windows ユーザープロファイルの
`.daz3d\dazscriptserver_token.txt` に置きます。Coco は WSL から Windows
PowerShell を呼び出して接続します。トークンはツール側で読み取り、LLM に渡しません。

チャットから「DAZ Studio のシーンのノード数を教えて」などと依頼できます。
`get_daz_scene_info` はノード数、`get_daz_scene_nodes` はノードのラベル一覧を取得します。
`execute_daz_script` は任意の DazScript を実行でき、シーンやファイルを変更できます。
確認画面はないため、信頼できるユーザーだけに Coco を公開してください。
タイムアウト後もスクリプトが実行される可能性があるため、再実行前にシーンを確認してください。

ポーズは `pose_from_description` で設定します。「G8F に腕組みポーズ」は
プリセット `arms_crossed`（`tools/daz/poses.py`。G8F で実測した値）です。
スクリプトは Python 側で組み立てるため、LLM がポーズのスクリプトを書いて構文エラーになることはありません。

写真・文書からのポーズは `tools/daz/pose_fit.py` と `tools/daz/scripts/fit_pose.dsa` で作ります。
どちらも「部位ごとの向き」（上腕・前腕・太もも・すね・頭。肩と腰で決める体の座標系 [左, 上, 前]）に変換し、
DAZ 内で各ボーンの回転を少しずつ動かして向きを合わせます（Genesis 8 / 8.1 / 3 のボーン名）。

- 写真: `pose_from_image`。MediaPipe Pose で人物の 3D 関節位置を推定します。
  `.venv` に `mediapipe` を入れ、`pose_landmarker_heavy.task` を `tools/daz/models/` に置きます
  （別の場所なら `COCO_POSE_MODEL`）。見えない部位は変更しません。
- 文書・文章: `read_pose_document`（txt / md / pdf。pdf は `pymupdf` が必要）で本文を読み、
  `pose_from_description` に部位ごとの向きの単語（down up forward back out in left right）を渡します。

手・指・背骨・腰の向きは合わせ込みの対象外です。

球Node（球マーカー）は `attach_daz_sphere_markers` で作ります（「TM の球Nodeを作って」など）。
スクリプト本体は `tools/daz/scripts/attach_sphere_markers.dsa` で、`tools/daz/spheres.py` が
`// COCO_CONFIG` の行だけを直径・対象プレフィックス・色に差し替えます。対象を省略すると
TM_SL（シアン）/ TM_SR（オレンジ）/ TM_FIN（黄）/ TM_KNOT（マゼンタ）に直径 1.3cm の球を付けます。
`exact: true` で 1 ノードだけを指定できます。実行前にユーザーの確認を挟み、1 回の Undo で戻せます。

### run_shell / run_powershell

LLM が書いたコマンドは、ユーザーが確認するまで実行しません（`/tools run_shell` のように指定したときも同じ）。
DAZ のシーン変更と同じ確認画面を返し、`POST /confirm` で承認されたら実行して、結果から答えます。
確認後は続けてツールを呼ばせません。どちらも 60 秒でタイムアウトします。

### query_pc

192.168.10.8:1564で提供されているsitryを介してDatabase pcへaccessする．

## coco.py の認証設定

`coco.py` は DokuWiki 接続に以下の環境変数を必要とします。`.env.example` を参照して実行環境に設定してください。`.env` は Git の追跡対象外です。

| Variable | Description |
| --- | --- |
| `WIKI_IT_URL` | DokuWiki XML-RPC endpoint |
| `WIKI_IT_USER` | DokuWiki user name |
| `WIKI_IT_PASSWORD` | DokuWiki password |
| `MONGODB_ACCESSOR_AUTHORIZATION` | MongoDB accessor API authorization header |

## Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | MongoDB接続状態を確認 |
| `POST` | `/{collection}` | ドキュメントを作成 |
| `GET` | `/{collection}?skip=0&limit=100` | ドキュメント一覧を取得 |
| `GET` | `/{collection}/{document_id}` | ドキュメントを取得 |
| `PATCH` | `/{collection}/{document_id}` | ドキュメントを更新 |
| `DELETE` | `/{collection}/{document_id}` | ドキュメントを削除 |

`{collection}` には `knowledge`、`history`、または `preferences` を指定します。作成リクエスト例:

```json
{
  "title": "MongoDB access",
  "content": "Knowledge document"
}
```

# else

## sitry

192.168.10.8:1564でaccessできる．
