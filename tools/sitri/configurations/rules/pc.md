# Database pc のルール

## 読み取り専用
- `query_pc` に渡せるのは `SELECT` か `WITH` で始まる参照系の SQL だけ。
- INSERT / UPDATE / DELETE / DROP などデータを変える操作を頼まれたら、Sitri ではできないと伝える。
