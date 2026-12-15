- http://192.168.10.7/dokuwiki_it/doku.php?id=pussy_cat.chroma
- \\Frontier\_9000\_900f\_90f0\90ff\90ff-0
- \\Frontier\_9000\_900f\900a\0000\0001
- \\Frontier\_9000\_900f\_9030\903b\0005\0003

# QA

## Q. `_answer_from_knowledge` について解説してください

`_answer_from_knowledge` は、`/tools sitri` の依頼文に `#query_pc` が無いときに使われる関数です。knowledge だけを根拠に、LLM を 1 回呼んで答えを作ります（[agent.py:255-267](../agent.py#L255-L267)）。

### 呼ばれるまで

```
/tools sitri りんごはどこ?
  → coco.py の run_tools_skill が目印を付けて run_sitri を呼ぶ
  → run_sitri で has_tool_mark(request) が False
  → _answer_from_knowledge("りんごはどこ?")
```

依頼文の前後の空白は、`run_sitri` が取り除いてから渡します。

### 処理の流れ

#### 1. messages を組み立てる（256-259 行）

```python
messages = [
    {"role": "system", "content": SitriAgent.knowledge_prompt},
    {"role": "user", "content": request},
]
```

- `knowledge_prompt` には、[KNOWLEDGE_MODE.md](../configurations/KNOWLEDGE_MODE.md) の指示文と `knowledge/` のファイルの中身がつながって入っています。
- `SITRI.md` と `rules/` は入れません。どちらも `query_pc` で SQL を投げる前提で書かれているので、入れるとモデルが DB を調べに行こうとしてしまうためです。
- 会話の履歴は渡しません。毎回、1 問 1 答です。

#### 2. LLM を 1 回呼ぶ（260-263 行）

```python
message = call_llm(messages)
```

- `tools` を渡していないので、モデルにはツールが見えません。ReAct のループも回しません。
- `call_llm` の中では今までどおり `Masker` がはたらきます。名前などの値をプレースホルダに置き換えて送り、応答の中で元に戻します。knowledge に書いた人名なども、この対象になります。
- LocalAI に接続できなかったときや応答の形が崩れていたときは、`call_llm` が `RuntimeError` を投げます。この関数はそのエラーの文を答えにして返します。

#### 3. ツール呼び出しが返ってきたとき（264-266 行）

ツールを渡していなくても、llama31 は本文に `{"name": "query_pc", "parameters": {...}}` のような JSON を書くことがあります。`call_llm` の最後にある `recover_text_tool_call` がこれを `tool_calls` に直すので、ここに来ます。

- そのツールは実行しません。`#query_pc` が無いときは DB を調べない、という仕様だからです。
- `KNOWLEDGE_NOT_FOUND_MESSAGE`（「knowledge にありません。…#query_pc を付けてください」）を返します。

#### 4. 本文を答えにする（267 行）

```python
return _response((message.get("content") or "").strip() or KNOWLEDGE_NOT_FOUND_MESSAGE, [])
```

- モデルの本文を前後の空白を除いて、そのまま答えにします。
- 本文が空のときも `KNOWLEDGE_NOT_FOUND_MESSAGE` にします。

### 戻り値

`_response(answer, [])` は、DB モードの ReAct と同じ形の dict です。

```python
{"tool": "sitri", "tool_result": None, "tool_results": [], "answer": "..."}
```

ツールを使っていないので、`tool_results` は空で、`tool_result` は `None` です。Coco はこの dict をそのまま `/tools` の応答にします。

### 気をつけるところ

- **「knowledge に無い」と判断するのはモデルです。** コードは本文の中身を確かめていません。モデルが KNOWLEDGE_MODE.md の指示を守らず一般知識で答えると、その答えがそのまま返ります。
- **答えが空のときも「knowledge にありません」になります。** モデルの不調で本文が空になったときも同じ文になるので、knowledge に本当に無いのか、モデルが失敗したのかは、答えだけでは区別できません。
- **knowledge は毎回全文が渡ります。** ファイルが増えるほど prompt が長くなり、llama31 のコンテキストに近づきます。

## Q. `SitriAgent.knowledge_prompt` はどこで組み立てていますか?

`SitriAgent.knowledge_prompt` は、agent.py の `SitriAgent` クラスで `build_knowledge_prompt()` の戻り値として作っています（[agent.py:110](../agent.py#L110)）。

```python
class SitriAgent:
    ...
    knowledge_prompt = build_knowledge_prompt()
```

クラス属性なので、作られるのは import のとき（Coco の起動時）に 1 回だけです。knowledge を変えたら Coco を再起動します。

本文の組み立ては [helpers/configuration_loader.py](../helpers/configuration_loader.py) が受け持ちます。

### build_knowledge_prompt（[configuration_loader.py:64-66](../helpers/configuration_loader.py#L64-L66)）

```python
def build_knowledge_prompt() -> str:
    return _join([_section(KNOWLEDGE_MODE_FILE), *_knowledge_sections()])
```

先頭が KNOWLEDGE_MODE.md、その後ろが knowledge/ の各ファイルになります。

使っている関数と定数は次のとおりです。

| 名前 | 行 | 役割 |
|---|---|---|
| `KNOWLEDGE_MODE_FILE` | [11](../helpers/configuration_loader.py#L11) | `configurations/KNOWLEDGE_MODE.md` |
| `KNOWLEDGE_DIR` | [13](../helpers/configuration_loader.py#L13) | `configurations/knowledge/` |
| `_knowledge_sections()` | [52-53](../helpers/configuration_loader.py#L52-L53) | knowledge/ の各ファイルを `_section` にかけた結果の並び |
| `_configuration_files()` | [36](../helpers/configuration_loader.py#L36) | 読むファイルを選ぶ。サブディレクトリも含めて `rglob` で探し、拡張子が `.md` / `.json` / `.yaml` / `.yml` のものだけを取る。`README.md` は除き、パス名順に並べる |
| `_section()` | [29](../helpers/configuration_loader.py#L29) | ファイルの中身の前に `<!-- knowledge/90001000.yaml -->` のような見出しを付ける。中身が空なら `""` を返す |
| `_read_text()` | [21](../helpers/configuration_loader.py#L21) | UTF-8 で読み、前後の空白を取る。読めないファイルは警告をログに出して飛ばす |
| `_join()` | [48](../helpers/configuration_loader.py#L48) | 空の節を除き、空行 1 つ（`"\n\n"`）でつなぐ |

### できあがる文字列の例

```
<!-- KNOWLEDGE_MODE.md -->
# Sitri (knowledge)
...

<!-- knowledge/90000010.yaml -->
root:
  ...

<!-- knowledge/90000100.md -->
# knowledge for Sitri
...
```

YAML や JSON は解析せず、テキストのまま入ります。

DB モード（`#query_pc`）の `SitriAgent.system_prompt` は、同じファイルの `build_system_prompt()`（[56](../helpers/configuration_loader.py#L56)）で作っています。こちらは `SITRI.md` → `rules/` → `knowledge/` の順で、knowledge の部分は同じ `_knowledge_sections()` を使います。
