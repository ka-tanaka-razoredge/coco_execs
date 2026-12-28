# 実データの集計(sailing_ships)

取得日: 2026-12-03。`doListByJson` の全8ページ(100件ずつ)、**767隻・disc 4,336個**(入れ子を含む)。
`json` は全件 `JSON.parse` できた(JSON5 は不要)。トップレベルは全件配列。

## レコード(1行 = 1隻)
| 列 | 型 | 内容 |
|---|---|---|
| `sailing_ship_id` | 数字の文字列 | 主キー |
| `name` | string | 題名。HTML 可。長さの中央値は9文字 |
| `resource` | string / null | 分類。下表 |
| `json` | string | disc 配列(JSON 文字列) |
| `created_at`, `modified_at` | `YYYY-MM-DD HH:MM:SS` | |
| `uris` | null | 全件 null |
| `tags` | `{id, value}[]` | API が付加。656隻はタグなし |

作成年: 2022年 19隻、2023年 59隻、2024年 265隻、2025年 242隻、2026年 182隻。

`resource` の上位: `SailingShip` 514 / `Ofar` 76 / `Cluster` 33 / `Www2w` 21 / null 20 / `Bottle` 10 / `Som` 9 / `Score` 7 / `Pattern` 6 / `Kadenz` 5 / `Screwball` 5 / `Sequence` 5。ほかは4隻以下(`Ambition`, `Game`, `GullAndGame`, `Soms`, `Bump`, `AttGrabber`, `Gradient`, `Synopsis` など)。

タグの上位: `overjoyed`(76番) 31 / `Ofar` 29 / `Bump` 10 / `Engine` 9 / `idl::breaking ball` 7 / `K` 7 / `ss` 5 / `wkj` 4。

## 1隻あたりの disc 数(トップレベル)
0個: 32 / 1個: 236 / 2個: 116 / 3個: 81 / 4個: 84 / 5個: 57 / 6個: 46 / 7個: 28 / 8〜10個: 46 / 11〜20個: 31 / 21個以上: 10

## type の分布
| type | disc 数 | 含む隻数 | 備考 |
|---|---|---|---|
| `Disc` | 2,194 | 527 | 最多。`top`/`left`/`contentsForFrontInner` が基本 |
| `Sail` | 1,147 | 614 | ほぼ `contentsForFrontInner` + 位置だけ |
| `Foundation` | 325 | 244 | **2025年以降の主流の器**(含む隻数: 2024年以前 0、2025年 61、2026年 180)。`discs` はフラットな配列。161隻は「Foundation 1個だけ」 |
| `Magazine` | 164 | 117 | `discs` は **配列の配列**(`[[disc, …]]`)。`views` は `["vertical"]` の形もある |
| `DiscForDcoml` | 103 | 65 | `dcoml`。**模範は id 427「Dcoml」**(行は `id`/`alias`/`style`/`top`/`left`/`m`/`l`) |
| `DiscForReadyMade` | 51 | 44 | subType: Cluster 28 / Matrix 10 / Reel 8 / SailingShip 3 / Ms 1 / ReactFlow 1 |
| `Hand` | 51 | 36 | 中身は `contentsForFrontOuter` |
| `PastOrFuture` | 47 | 39 | `discs` は配列の配列。`isPast` は必ずある |
| `MetalTape` | 41 | 36 | `height` 必須 |
| `VerticalDisc` | 41 | 17 | 細長い(例 幅16×高さ132)。`duration` を持つ |
| `Cube` | 35 | 8 | 位置と `z` だけ |
| `DiscForDcosml` | 32 | 11 | |
| `Cable` | 15 | 10 | `bp`/`ep`/`ex1`/`allow`。subType `gliss.` が3つ |
| `Carousel` | 14 | 11 | `contents: [{ html }]` |
| `Ml` | 8 | 2 | `message`(文字列配列)、`alias` |
| `FullDisc` | 1 | 1 | |
| type なし | 64 | 20 | Tank は Disc として描く |

## 値の型と書き方の揺れ(生成側で正規化すべき点)
- `contentsFor*`: 文字列が大半。行ごとの **文字列配列**(HTML を1行ずつ)も多い(例 `contentsForFrontInner` 配列 560件 / 文字列 2,751件)。
- `left`/`top`/`width`/`height`/`z`/`duration`: 数値が基本だが、**数字の文字列**もある(少なくとも `left` 155件、`top` 99件)。
- `identifier`: **プレースホルダが多い**(`"id-"`, `"id-lane-"` など 2,510件)。380隻で重複がある。描画は動くが、イベントの宛先としては機能しない。
- キーの誤記(少なくとも): `idenfitier` 2 / `identifieer` 2 / `identifer` 1 / `contentsFrontInner` 1。type の誤記: `Magine` 1。
- **コメント用の疑似 disc**: `{"type": "----------comment"}`、`{"type": "-----…-----comment", "body": "flux<Dcoml>"}`。描画されない。
- `Disc` の `buildContents: {rows, columns}`(7件)はコンポーネントが読まないプロパティ。
- `Reel` は `reel: { comingIfs: string[], firstY, secondY }`。
- 中身に HTML を含む文字列は 1,141個。`<div class='nowrap'>`、`<span class="var">`、`<span title='…'>`、`<img src='https://razor-edge.net/r/…'>` などが使われている。
- 中身の言語は日本語と英語が混在。`A ON B`、`A cause B`、`√` などの記法が繰り返し現れる(意味は要確認)。

## LLM に渡している内容
この集計から、生成に必要な部分だけを `configurations/` に移した。
- 生成で目指す形(Foundation を器にする現行の書き方): `configurations/HIDEKO.md`(人向けの説明は `documents/README.md` の「SailingShip と domestic JSON」)
- 書き方の揺れを持ち込まないためのルール: `configurations/rules/normalization.md`
- 変換例: `configurations/examples/*.json`(自然言語 → 既定の形。1件1ファイル)

実データの代表例(13隻、type ごとに最小のもの)は `documents/examples-real-data.json` に置き、LLM には渡さない。
few-shot に入れると、llama31 がこの例を丸写しし、既定の形(Foundation 1つ、Sail と Disc のペア)に従わなかったため(2026-12-03 に実機で確認)。
