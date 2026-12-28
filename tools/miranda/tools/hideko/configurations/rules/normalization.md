# disc の書き方のルール

既存データには書き方の揺れがある。生成する JSON は次のルールに従い、揺れを持ち込まない。

## 値の型
- `left` / `top` / `width` / `height` / `z` / `duration` は **数値** で書く。`"100"` のような数字の文字列にしない。
- `contentsFor*` は HTML 文字列で書く。複数行に分けたいときだけ文字列配列にしてよい。

## identifier
- すべての disc に `identifier` を書く。
- 値はプレースホルダにする。`Foundation` は `"id-lane-"`、それ以外は `"id-"`。
- 一意な値を自分で考えて付けない。一意な値への振り直しは後処理で行う。

## キーと type の綴り
- キーは正しい綴りで書く。誤り: `idenfitier`, `identifieer`, `identifer`(正: `identifier`)、`contentsFrontInner`(正: `contentsForFrontInner`)。
- `type` は `disc-types.md` の一覧にある値だけを使う。誤り: `Magine`(正: `Magazine`)。

## 入れ子の形
- `Foundation.discs` はフラットな配列(`[disc, …]`)。
- `Magazine.discs` と `PastOrFuture.discs` は配列の配列(`[[disc, …], …]`)。
- `Carousel.contents` は `[{ "html": "…" }]`。

## type ごとの必須項目
- `MetalTape`: `height` を必ず書く。
- `PastOrFuture`: `isPast` を必ず書く。
- `Hand`: 中身は `contentsForFrontOuter` に書く。
- `DiscForReadyMade`: `subType` と、それを camelCase にしたキー(例 `subType: "Matrix"` なら `matrix`)、`views` を書く。`subType` は `disc-types.md` の一覧にある値だけを使う(未知の値は黙って何も描かれない)。`type` に subType の名前(`"Cluster"` など)を書かない。

## 書かないもの
- コメント用の疑似 disc(`{"type": "----------comment"}` など)。
- コンポーネントが読まないプロパティ(例 `Disc` の `buildContents`)。
- 描画されない type: `Pyramid`, `Timecode`。
- `isReact`(関数が必要なので JSON では使えない)。
