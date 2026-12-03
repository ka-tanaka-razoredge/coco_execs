# HTML のルール

`contentsFor*` などの中身は HTML としてそのまま描画される。生成する HTML は次のルールに従う。

## 入れてはいけないもの
- `<script>` 要素。
- イベント属性(`onclick`, `onerror`, `onload`, `onmouseover` など、`on` で始まる属性すべて)。
- `javascript:` で始まる URL(`href`, `src` など、URL を取るすべての属性。大文字小文字や前後の空白が違っても同じ扱い)。

## 使ってよいもの
既存データで使われている、表示のための要素と属性。
- 例: `<div class='nowrap'>`、`<span class="var">`、`<span title='…'>`、`<br>`
