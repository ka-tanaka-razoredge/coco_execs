# Coco vs. Miranda

利用されています。ただしインスタンス化はされておらず、**クラス属性を設定値の入れ物として読んでいるだけ**です。

## TODO

  - [ ] mirandaはholdingsに徹するべきでは?
    - ![alt text](image.png)
  - [ ] AndyがDatabase razoredgeとの通信を担うのではなかったか?
    - razoredgeにAndyというuserが定義されているのがその証左


## 使われ方

**1. `system_prompt`：RAG のシステムプロンプトに埋め込まれる**
[coco.py:605](coco_execs/coco.py#L605) の `rag_messages()` で、system メッセージに次の形で入ります。
```python
f"Miranda agent guidance: {MirandaAgent.system_prompt} "
```

**2. `tool_spec`：LLM に渡すツール定義（`miranda` ツール）になる**

> 2026-12-13 (2): Coco の LLM に見せる Miranda 関係のツールを `miranda` だけにしました。Hideko / Andy / Yukari とそのツールは Coco の `LLM_TOOL_LIST` に入りません。`run_wiki_tool_react()` と coco.py 側の `MIRANDA_TOOL_LIST` は廃止し、Coco が `miranda` を呼んだら Miranda の答えをまとめ直さずに返します (`_run_miranda_route`)。
>
> 2026-12-13: `tool_spec`(`miranda` ツール = `wiki_do` の別名)は廃止しました。wiki_do のツール定義は `tools/miranda/tools/wiki_do.py` の `TOOL_SPEC` に移り、`MIRANDA_TOOL_LIST` の先頭に入っています。以下は廃止前の記録です。
- [agent.py:176-180](coco_execs/tools/miranda/agent.py#L176-L180) の `MIRANDA_TOOL_LIST` に、`query_razor_edge` と `get_tweets` と一緒に入ります。
- coco.py ではこれを `MIRANDA_AGENT_TOOL_LIST` として読み込み、次の2か所で使います。
  - [coco.py:758](coco_execs/coco.py#L758)：全体のツール一覧 `LLM_TOOL_LIST` に展開
  - [coco.py:794-797](coco_execs/coco.py#L794-L797)：wiki 系ツールと合わせて、coco.py 側の `MIRANDA_TOOL_LIST` を作る
- LLM が `miranda`・`query_razor_edge`・`get_tweets` のどれかを呼ぶと、[coco.py:1932](coco_execs/coco.py#L1932) の分岐から `run_wiki_tool_react()`（[coco.py:1313](coco_execs/coco.py#L1313)）に入り、ReAct ループで処理されます。
- `miranda` ツールを実際に実行するのは [agent.py:185](coco_execs/tools/miranda/agent.py#L185) の `handle_wiki_do`（DokuWiki 操作）です。つまり `miranda` は `wiki_do` の別名です。

**3. テスト**
[test_coco_tool_errors.py:20](coco_execs/tests/test_coco_tool_errors.py#L20) で `MirandaAgent.system_prompt` の文言を確認しています。

## 使われていない部分
- `model = "llama31"`：コード内に参照が見つかりませんでした。
- `name`：`tool_spec` の中で使われるだけで、外からは参照されていません。

まとめると、`MirandaAgent` は「エージェント」という名前ですが、実際には**プロンプトとツール定義を置いておく定数用のクラス**として使われています。
