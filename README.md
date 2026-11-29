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
