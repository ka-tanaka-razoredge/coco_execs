# データの取得元

## API(CakePHP 2系 `/var/www/html/gold`)
- 全体に Basic 認証(`.htaccess`)。
- `GET /gold/sailing_ships/doListByJson?page=N[&limit=M][&resource=R]`
  - `SailingShipsController::doListByJson` → `SailingShipUseCase::fetchPage`
  - **`limit` は効かない**。UseCase が `limit => 100` で固定しているため、1ページ100件。
  - `page` は 1 始まり(CakePHP の `page`)。空配列が返ったら終わり。
  - `resource` を渡すと `sailing_ships.resource` で絞り込む。
  - 各要素 = `sailing_ships` の1行(列そのまま)+ `tags`(`TagsRecordUseCase('MySQL')->fetchListByResourceId('sailing_ships', sailing_ship_id)`)。
  - `json` 列は文字列のまま返る(要 `JSON.parse`。2026-12-03 時点で全件が厳密な JSON として読めた)。
- `GET /gold/sailing_ships/findById?id=N`
  - `SailingShip::findById` が文字列連結で `[{"resource": ..., "id": ..., "name": ..., "json": <json列をそのまま>}]` を返す。
  - `json` 列が不正だとレスポンス全体が不正になる。`name` にダブルクォートがあっても壊れる。
- `GET /gold/sailing_ships/doListForOverjoyed`: タグ 76 が付いた SailingShip の `sailing_ship_id, name`。

## DB(MySQL、CakePHP の `default` 接続、host=localhost)
- `sailing_ships`: 列は `sailing_ship_id`(主キー), `name`, `resource`, `json`, `uris`, `created_at`, `modified_at`(API の返り値から判明)。2026-12-03 時点で767行。
- `tags_records`: `tag_id`, `record_id` ほか。`sailing_ships` とは `record_id = sailing_ship_id` で結ぶ。
- 列の型・制約は未確認(DB への直接アクセスは未許可のため)。

## 関連
- `SailingShipSlicesController` / `SailingShipSlice` モデルもある(未調査)。
- 一覧 UI: `pages/catalogs/sailingships/index.tsx`(`Zapper bo='sailing_ships'`)。`value.Bottle` を読んでいるが、doListByJson は `Bottle` キーを返さないので旧仕様の名残と思われる。

## データの流れ
1. DB(MySQL)`sailing_ships` テーブル。1行 = 1隻の SailingShip。`json` 列が disc 配列。
2. CakePHP アプリ `/var/www/html/gold`(157.7.196.174、Basic認証あり)が API で返す。
   - 一覧: `GET https://razor-edge.net/gold/sailing_ships/doListByJson?page=N`
   - 1件: `GET https://razor-edge.net/gold/sailing_ships/findById?id=N` → `[{ resource, id, name, json }]`
3. Next.js アプリ `/data/var/www/next` が組み立てる。
   - `pages/catalogs/sailingships/detail.tsx`: `findById` の `json` を `JSON.stringify` して `tank.current.setAllDiscs({ value })` に渡す
   - `components/disc_system/Tank.tsx`: `JSON.parse` した配列を disc ごとに描画する。`type` が無いか `'Disc'` なら Disc、いくつかは Tank 内で直接描画、それ以外は `useDiscFactory().createDisc(disc, ref)` に回す
   - `hooks/disc_system/disc_factory.tsx`: `type`(と `subType`)で分岐してコンポーネントを作る

## 実装メモ
- Tank の外部操作は Command ではなく Event(`pushDisc`, `moveY`, `forwardCurrentIndex`, `disc resized`)で行う設計。
- コード側に型定義はほぼ無い(`// @ts-nocheck`)。正は「実データ」と「コンポーネントが読むプロパティ」の両方。
