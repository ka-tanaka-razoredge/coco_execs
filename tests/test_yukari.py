"""Tests for Yukari (Miranda's agent for tweets and the Do DokuWiki)."""

import json
import re

import pytest

import coco
from tools.miranda import agent as miranda
from tools.miranda.tools.yukari import agent as yukari
from tools.miranda.tools.yukari.tools import rag


@pytest.fixture(autouse=True)
def empty_rag_dir(tmp_path, monkeypatch):
    """本物の configurations/knowledge_on_demand/ (実例集の写しなど) を読まないよう、空のフォルダにする。"""
    directory = tmp_path / "rag"
    monkeypatch.setattr(rag, "KNOWLEDGE_ON_DEMAND_DIR", directory)
    monkeypatch.setattr(rag, "RAG_DIR", directory / "catalogs")
    return directory


def test_registered_as_miranda_tool():
    names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
    for name in ("yukari", "get_tweets", "wiki_do", "search_knowledge_on_demand"):
        # Coco の LLM 呼び出しには渡さない (Coco は miranda に依頼するだけ)
        assert name not in names
        assert name in miranda.MIRANDA_TOOL_HANDLERS
    # Miranda の LLM 呼び出しには Yukari だけを渡し、Yukari のツールは渡さない
    assert "yukari" in miranda.MIRANDA_OWN_TOOL_NAMES
    assert "get_tweets" not in miranda.MIRANDA_OWN_TOOL_NAMES
    assert "wiki_do" not in miranda.MIRANDA_OWN_TOOL_NAMES
    assert "search_knowledge_on_demand" not in miranda.MIRANDA_OWN_TOOL_NAMES


def test_run_miranda_returns_yukari_answer_without_second_llm_call(monkeypatch):
    calls = []

    def fake_call_llm(messages, tools=None):
        calls.append(messages)
        return {"choices": [{"message": tool_call("yukari", {"request": "devil の tweet"})}]}

    monkeypatch.setattr(coco, "call_llm", fake_call_llm)
    monkeypatch.setitem(
        coco.TOOL_HANDLERS, "yukari", lambda args: {"answer": f"got {args['request']}", "tool_results": []}
    )

    result = coco.run_miranda("devil の tweet")

    assert len(calls) == 1
    assert result["answer"] == "got devil の tweet"


def tool_call(name, args, call_id="call_1"):
    return {
        "content": "",
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        ],
    }


def fake_llm(monkeypatch, replies):
    calls = []
    replies = iter(replies)

    def fake_call_llm(messages, tools=None):
        calls.append((list(messages), tools))
        return next(replies)

    monkeypatch.setattr(yukari, "call_llm", fake_call_llm)
    return calls


def test_fetches_tweets_and_answers(monkeypatch):
    calls = fake_llm(
        monkeypatch,
        [tool_call("get_tweets", {"keyword": "devil"}), {"content": "devil の tweet は 1 件です。"}],
    )
    fetched = []

    def fake_get_tweets(page=1, limit=100, keyword=None):
        fetched.append((page, limit, keyword))
        return [{"text": "devil"}]

    monkeypatch.setattr(yukari, "get_tweets", fake_get_tweets)

    result = yukari.yukari("devil を含む tweet は?")

    assert result["answer"] == "devil の tweet は 1 件です。"
    assert fetched == [(1, 100, "devil")]
    assert result["tool_results"] == [
        {"tool": "get_tweets", "arguments": {"keyword": "devil"}, "result": [{"text": "devil"}]}
    ]
    assert calls[0][1] == yukari.YUKARI_OWN_TOOL_LIST
    assert calls[1][0][-1]["role"] == "tool"
    assert '"devil"' in calls[1][0][-1]["content"]


def test_wiki_search_then_get_page(monkeypatch):
    fake_llm(
        monkeypatch,
        [
            tool_call("wiki_do", {"action": "search", "keyword": "start"}, "call_1"),
            tool_call("wiki_do", {"action": "get_page", "page": "start"}, "call_2"),
            {"content": "start ページの内容です。"},
        ],
    )

    class FakeWiki:
        def search(self, keyword):
            return [{"id": keyword}]

        def get_page(self, page):
            return f"====== {page} ======"

    monkeypatch.setattr(yukari, "get_wiki_do", lambda: FakeWiki())

    result = yukari.yukari("start ページを読んで")

    assert result["answer"] == "start ページの内容です。"
    assert [r["result"] for r in result["tool_results"]] == [[{"id": "start"}], "====== start ======"]


def test_tool_error_is_shown_to_llm(monkeypatch):
    calls = fake_llm(
        monkeypatch,
        [tool_call("wiki_do", {"action": "get_page"}), {"content": "ページ名が必要です。"}],
    )

    result = yukari.yukari("ページを読んで")

    assert result["tool_results"][0]["result"] == {"error": "page is required when action=get_page"}
    assert "page is required" in calls[1][0][-1]["content"]


def test_unknown_tool_is_an_error_result(monkeypatch):
    fake_llm(monkeypatch, [tool_call("andy", {"question": "q"}), {"content": "できません。"}])

    result = yukari.yukari("q")

    assert "unknown tool: andy" in result["tool_results"][0]["result"]["error"]


def test_last_step_has_no_tools(monkeypatch):
    replies = [tool_call("wiki_do", {"action": "list_pages"}, f"call_{i}") for i in range(yukari.MAX_STEPS - 1)]
    calls = fake_llm(monkeypatch, [*replies, {"content": "一覧です。"}])

    class FakeWiki:
        def list_pages(self):
            return ["start"]

    monkeypatch.setattr(yukari, "get_wiki_do", lambda: FakeWiki())

    result = yukari.yukari("一覧")

    assert result["answer"] == "一覧です。"
    assert len(calls) == yukari.MAX_STEPS
    assert [tools for _, tools in calls][-1] is None


def split_note(content):
    note, body = content.split("\n", 1)
    return note, json.loads(body)


def test_long_list_is_cut_by_item_with_total_count(monkeypatch):
    calls = fake_llm(monkeypatch, [tool_call("get_tweets", {}), {"content": "答えです"}])
    tweets = [{"tweetId": i, "value": "あ" * 300} for i in range(100)]
    monkeypatch.setattr(yukari, "get_tweets", lambda **_: tweets)

    result = yukari.yukari("q")

    content = calls[1][0][-1]["content"]
    assert len(content) <= yukari.TOTAL_RESULT_CHAR_LIMIT
    note, shown = split_note(content.removesuffix(yukari.ANSWER_LANGUAGE_REMINDER))
    assert "全 100 件" in note
    assert f"先頭 {len(shown)} 件" in note
    assert 0 < len(shown) < 100
    assert shown == tweets[: len(shown)]
    # 呼び出し元には切らずに返す
    assert result["tool_results"][0]["result"] == tweets


def test_short_result_is_not_changed():
    assert yukari.render_result([{"a": "あ"}], 100) == '[{"a": "あ"}]'


def test_list_in_dict_is_cut_by_item():
    note, shown = split_note(yukari.render_result({"page": 1, "tweets": ["x" * 50] * 100}, 1000))

    assert "全 100 件" in note
    assert shown["page"] == 1
    assert 0 < len(shown["tweets"]) < 100


@pytest.mark.parametrize("result", ["行\n" * 5000, ["x" * 5000], {"a": "x" * 5000}])
def test_long_text_is_cut_with_total_length(result):
    content = yukari.render_result(result, 1000)

    assert len(content) <= 1000
    assert "文字。以下は先頭" in content


def test_total_of_all_tool_results_is_limited(monkeypatch):
    replies = [tool_call("wiki_do", {"action": "search", "keyword": "k"}, "call_0")]
    replies += [tool_call("wiki_do", {"action": "get_page", "page": f"p{i}"}, f"call_{i}") for i in (1, 2)]
    sent = []
    pending = iter([*replies, {"content": "答えです"}])

    def fake_call_llm(messages, tools=None):
        sent.append([message["content"] for message in messages if message["role"] == "tool"])
        return next(pending)

    class FakeWiki:
        def search(self, keyword):
            return [{"id": "p1"}]

        def get_page(self, page):
            return page + "x" * 20000

    monkeypatch.setattr(yukari, "call_llm", fake_call_llm)
    monkeypatch.setattr(yukari, "get_wiki_do", lambda: FakeWiki())

    yukari.yukari("q")

    limit = yukari.TOTAL_RESULT_CHAR_LIMIT
    assert [len(contents) for contents in sent] == [0, 1, 2, 3]
    assert all(sum(map(len, contents)) <= limit for contents in sent)
    # 短い結果はそのまま残り、余りは長い結果が使う
    assert sent[3][0] == '[{"id": "p1"}]'
    assert len(sent[2][1]) > limit * 0.9
    assert "p1x" in sent[3][1] and "p2x" in sent[3][2]


def test_only_last_tool_result_asks_for_japanese_answer(monkeypatch):
    sent = []
    pending = iter(
        [
            tool_call("wiki_do", {"action": "search", "keyword": "kadenz"}, "call_1"),
            tool_call("wiki_do", {"action": "get_page", "page": "kadenz.index"}, "call_2"),
            {"content": "答え"},
        ]
    )

    def fake_call_llm(messages, tools=None):
        sent.append([message["content"] for message in messages if message["role"] == "tool"])
        return next(pending)

    class FakeWiki:
        def search(self, keyword):
            return [{"id": "kadenz.index"}]

        def get_page(self, page):
            return "Tonic"

    monkeypatch.setattr(yukari, "call_llm", fake_call_llm)
    monkeypatch.setattr(yukari, "get_wiki_do", lambda: FakeWiki())

    result = yukari.yukari("brief about kadenz")

    reminder = yukari.ANSWER_LANGUAGE_REMINDER
    assert [[content.endswith(reminder) for content in contents] for contents in sent] == [[], [True], [False, True]]
    # 呼び出し元に返す結果には混ぜない
    assert result["tool_results"][-1]["result"] == "Tonic"


def test_english_answer_is_translated(monkeypatch):
    calls = fake_llm(monkeypatch, [{"content": "Kadenz has four parts."}, {"content": "Kadenz は 4 つの部分からなる。"}])

    assert yukari.yukari("brief about kadenz")["answer"] == "Kadenz は 4 つの部分からなる。"
    assert calls[1][0][-1]["content"] == "Kadenz has four parts."
    assert calls[1][1] is None


def test_japanese_answer_is_not_translated(monkeypatch):
    calls = fake_llm(monkeypatch, [{"content": "Kadenz の説明です。"}])

    assert yukari.yukari("brief about kadenz")["answer"] == "Kadenz の説明です。"
    assert len(calls) == 1


def test_answer_is_kept_when_translation_fails(monkeypatch):
    def fail(messages, tools=None):
        raise RuntimeError("down")

    monkeypatch.setattr(yukari, "call_llm", fail)

    assert yukari.ensure_japanese("English") == "English"


def test_empty_request_is_rejected():
    with pytest.raises(ValueError):
        yukari.yukari("  ")


def test_system_prompt_has_yukari_md():
    assert yukari.build_system_prompt().startswith("# Yukari")


def test_call_llm_unmasks_tool_arguments(monkeypatch):
    sent = {}

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            content = sent["payload"]["messages"][-1]["content"]
            placeholder = re.search(r"<<V\d+>>", content).group(0)
            return {
                "choices": [
                    {"message": tool_call("get_tweets", {"keyword": placeholder})}
                ]
            }

    def fake_post(url, json, timeout):
        sent["payload"] = json
        return FakeResponse()

    monkeypatch.setattr(yukari.requests, "post", fake_post)

    message = yukari.call_llm([{"role": "user", "content": "keyword { name: 仰木 彬 } で探して"}])

    assert "仰木 彬" not in sent["payload"]["messages"][-1]["content"]
    assert json.loads(message["tool_calls"][0]["function"]["arguments"]) == {"keyword": "仰木 彬"}


# ---------- RAG (実例集の写し) ----------

CATALOG_PAGE = """====== . ======

<html><style>.x { color: red; }</style><div>前書き&emsp;です</div></html>

===== spin off able =====

  - spinning volley
  - smash@Tennis

==== . ====

カウンターの実例

===== risky =====

綱渡り
"""


def test_dokuwiki_headings_become_markdown_and_html_is_removed():
    text = rag.dokuwiki_to_markdown("catalog.sport", CATALOG_PAGE)

    assert text.splitlines()[0] == "<!-- page: catalog.sport -->"
    assert "# ." in text.splitlines()
    assert "## spin off able" in text.splitlines()
    assert "### ." in text.splitlines()
    assert "前書き\u2003です" in text
    assert "color" not in text and "<div>" not in text


def test_passages_are_labeled_with_page_and_named_headings():
    markdown = rag.dokuwiki_to_markdown("catalog.sport", CATALOG_PAGE)

    passages = rag.split_passages("catalog.sport", markdown)

    assert [passage["content"] for passage in passages] == [
        "[catalog.sport] 前書き\u2003です",
        "[catalog.sport / spin off able] - spinning volley\n- smash@Tennis",
        # 「.」だけの見出しは飛ばし、上の見出しを使う
        "[catalog.sport / spin off able] カウンターの実例",
        "[catalog.sport / risky] 綱渡り",
    ]


def test_long_section_is_split_into_short_passages():
    markdown = "# 長い節\n" + "\n".join("あ" * 100 for _ in range(20))

    passages = rag.split_passages("catalog.hand", markdown)

    assert len(passages) > 1
    assert all(len(passage["content"]) <= rag.PASSAGE_CHARS for passage in passages)
    assert all(passage["content"].startswith("[catalog.hand / 長い節] ") for passage in passages)


def test_retrieve_returns_matching_passages_best_first(empty_rag_dir):
    empty_rag_dir.mkdir()
    (empty_rag_dir / "catalog.sport.md").write_text(
        "# smash\nsmash の実例。smash@Tennis\n# volley\nvolley の実例\n# 綱渡り\n高所の綱渡り", encoding="utf-8"
    )

    assert [passage["heading"] for passage in rag.retrieve("smash や volley")] == ["smash", "volley"]
    assert [passage["heading"] for passage in rag.retrieve("綱渡りの例")] == ["綱渡り"]
    assert rag.retrieve("kadenz") == []


def test_retrieve_returns_nothing_without_rag_files():
    assert rag.retrieve("smash") == []


def test_import_pages_saves_markdown(tmp_path):
    class FakeWiki:
        def get_page(self, page):
            return "===== smash =====\nsmash の実例" if page == "catalog.sport" else ""

    [path] = rag.import_pages(FakeWiki(), ["catalog.sport"], tmp_path)

    assert path == tmp_path / "catalog.sport.md"
    assert "## smash" in path.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="catalog.hand"):
        rag.import_pages(FakeWiki(), ["catalog.hand"], tmp_path)


def write_rag_page(directory):
    directory.mkdir()
    (directory / "catalog.sport.md").write_text("# smash\nsmash@Tennis の実例", encoding="utf-8")


def test_search_knowledge_on_demand_is_one_of_yukaris_tools():
    assert rag.SEARCH_KNOWLEDGE_ON_DEMAND_TOOL_SPEC in yukari.YUKARI_OWN_TOOL_LIST
    assert "search_knowledge_on_demand" in [tool["name"] for tool in miranda.list_miranda_tools("yukari")]
    # `/tools yukari #search_knowledge_on_demand ...` の符帳で、このツールだけを使わせられる
    assert miranda.marked_tools("yukari", "#search_knowledge_on_demand smash の実例") == ["search_knowledge_on_demand"]


def test_search_knowledge_on_demand_returns_labeled_passages(empty_rag_dir):
    write_rag_page(empty_rag_dir)

    assert rag.search_knowledge_on_demand("smash") == "[catalog.sport / smash] smash@Tennis の実例"
    assert rag.search_knowledge_on_demand("kadenz") == rag.NOT_FOUND
    with pytest.raises(ValueError):
        rag.search_knowledge_on_demand(" ")


def test_search_knowledge_on_demand_reads_every_markdown_file_including_subfolders(empty_rag_dir):
    (empty_rag_dir / "catalogs").mkdir(parents=True)
    (empty_rag_dir / "catalogs" / "catalog.sport.md").write_text("# smash\nsmash@Tennis の実例", encoding="utf-8")
    (empty_rag_dir / "dictionary.md").write_text("# Reflexive\nポンコツは Reflexive と書き換える", encoding="utf-8")
    # Markdown 以外 (Zone.Identifier など) は読まない
    (empty_rag_dir / "notes.txt").write_text("# Reflexive\ntxt", encoding="utf-8")

    assert rag.search_knowledge_on_demand("smash") == "[catalog.sport / smash] smash@Tennis の実例"
    assert rag.search_knowledge_on_demand("Reflexive") == "[dictionary / Reflexive] ポンコツは Reflexive と書き換える"


def test_weak_matches_are_not_returned(empty_rag_dir):
    empty_rag_dir.mkdir()
    (empty_rag_dir / "catalog.sport.md").write_text(
        "# smash\nsmash smash smash volley\n# 他\nvolley だけ", encoding="utf-8"
    )

    # 1 位の点の半分に届かない節は返さない
    assert [passage["heading"] for passage in rag.retrieve("smash volley")] == ["smash"]


def test_yukari_calls_search_knowledge_on_demand_and_answers(monkeypatch, empty_rag_dir):
    write_rag_page(empty_rag_dir)
    calls = fake_llm(
        monkeypatch,
        [tool_call("search_knowledge_on_demand", {"keyword": "smash"}), {"content": "smash@Tennis があります。"}],
    )

    # 目印の語 (実例 など) がない依頼なので、コードは先に検索しない
    result = yukari.yukari("smash は?")

    assert result["answer"] == "smash@Tennis があります。"
    assert result["tool_results"] == [
        {
            "tool": "search_knowledge_on_demand",
            "arguments": {"keyword": "smash"},
            "result": "[catalog.sport / smash] smash@Tennis の実例",
        }
    ]
    assert "[catalog.sport / smash]" in calls[1][0][-1]["content"]


@pytest.mark.parametrize(
    "request_text, keyword",
    [
        ("#wiki_do catalogからHandを見繕ってください（見繕う: ふさわしいものを選んで揃える）", "catalogからHandを見繕ってください"),
        ("smashの実例を教えて", "smashの実例を教えて"),
        ("Sportを選んで", "Sportを選んで"),
        ("Sportとは何か", None),
        ("colaのtweet", None),
    ],
)
def test_catalog_search_keyword(request_text, keyword):
    assert yukari.catalog_search_keyword(request_text) == keyword


def test_catalog_request_is_searched_before_the_first_llm_call(monkeypatch, empty_rag_dir):
    write_rag_page(empty_rag_dir)
    calls = fake_llm(monkeypatch, [{"content": "smash@Tennis があります。"}])

    result = yukari.yukari("#wiki_do smash の実例を見繕って（見繕う: 選んで揃える）", tools=["wiki_do"])

    assert result["tool_results"] == [
        {
            "tool": "search_knowledge_on_demand",
            "arguments": {"keyword": "smash の実例を見繕って"},
            "result": "[catalog.sport / smash] smash@Tennis の実例",
            "prefetched": True,
        }
    ]
    # LLM には、ツールを呼んだのと同じ形 (assistant の tool_calls と tool の結果) で渡る
    first_messages, first_tools = calls[0]
    assert first_messages[2]["tool_calls"][0]["function"]["name"] == "search_knowledge_on_demand"
    assert first_messages[3]["role"] == "tool"
    # 文字列の結果も JSON にして渡す (ほかのツール結果と同じ)
    assert first_messages[3]["content"].startswith('"[catalog.sport / smash] smash@Tennis の実例"')
    assert first_messages[3]["content"].endswith(yukari.ANSWER_LANGUAGE_REMINDER)
    # LLM が呼べるツールの回数は減らない (最初の呼び出しにもツールを渡す)
    assert first_tools


def test_no_prefetch_when_nothing_is_found_or_tool_not_allowed(monkeypatch, empty_rag_dir):
    write_rag_page(empty_rag_dir)
    calls = fake_llm(monkeypatch, [{"content": "a です"}, {"content": "b です"}])

    # 目印の語 (例) はあるが、写しに当たる語がない
    yukari.yukari("kadenzの例は?")
    yukari.yukari("smash の実例の tweet", tools=["get_tweets"])

    assert [len(messages) for messages, _ in calls] == [2, 2]


def test_search_knowledge_on_demand_without_keyword_is_an_error_result(monkeypatch):
    fake_llm(monkeypatch, [tool_call("search_knowledge_on_demand", {}), {"content": "直します"}])

    result = yukari.yukari("実例は?")

    assert "keyword is required" in result["tool_results"][0]["result"]["error"]


def test_search_terms_skip_hiragana_only_pairs_and_common_english_words():
    terms = rag.search_terms("brief about smash の実例を教えてください")

    assert "smash" in terms and "実例" in terms
    assert not {"brief", "about", "くだ", "さい", "えて"} & terms


def test_rare_terms_weigh_more_than_common_ones(empty_rag_dir):
    empty_rag_dir.mkdir()
    pages = "\n".join(f"# 節{index}\n実例 実例 実例" for index in range(9)) + "\n# smash\nsmash の実例"
    (empty_rag_dir / "catalog.sport.md").write_text(pages, encoding="utf-8")

    assert rag.retrieve("smash の実例", limit=1)[0]["heading"] == "smash"


def test_wiki_do_mark_also_allows_search_knowledge_on_demand(monkeypatch):
    calls = fake_llm(monkeypatch, [{"content": "答えです"}])

    yukari.yukari("#wiki_do catalog から Hand を", tools=["wiki_do"])

    assert [tool["function"]["name"] for tool in calls[0][1]] == ["wiki_do", "search_knowledge_on_demand"]


def test_get_tweets_mark_does_not_add_other_tools(monkeypatch):
    calls = fake_llm(monkeypatch, [{"content": "答えです"}])

    yukari.yukari("#get_tweets cola", tools=["get_tweets"])

    assert [tool["function"]["name"] for tool in calls[0][1]] == ["get_tweets"]


# ---------- Redmine #574: 波かっこと LocalAI の 500 ----------

def test_braces_in_text_results_are_made_full_width():
    assert yukari.soften_braces("{there: [G2, G1]}") == "｛there: [G2, G1]｝"
    # JSON の結果 (tweets など) は変えない
    assert yukari.soften_braces([{"text": "{a}"}]) == [{"text": "{a}"}]


def test_text_result_reaches_llm_without_ascii_braces(monkeypatch):
    calls = fake_llm(
        monkeypatch,
        [tool_call("wiki_do", {"action": "get_page", "page": "catalog.hand"}), {"content": "答えです"}],
    )

    class FakeWiki:
        def get_page(self, page):
            return '{name: "番狂わせ"}'

    monkeypatch.setattr(yukari, "get_wiki_do", lambda: FakeWiki())

    result = yukari.yukari("catalog.hand を読んで")

    content = calls[1][0][-1]["content"]
    assert "{" not in content and "}" not in content
    assert "｛name" in content
    # 呼び出し元に返す結果は、元のまま
    assert result["tool_results"][0]["result"] == '{name: "番狂わせ"}'


def test_server_error_with_tools_is_answered_without_tools(monkeypatch):
    calls = []

    def fake_call_llm(messages, tools=None):
        calls.append(tools)
        if tools:
            raise yukari.LLMServerError("500")
        return {"content": "ツールなしの答えです"}

    monkeypatch.setattr(yukari, "call_llm", fake_call_llm)

    result = yukari.yukari("smash は?")

    assert result["answer"] == "ツールなしの答えです"
    assert calls[0] and calls[1] is None


def test_call_llm_raises_server_error_on_5xx(monkeypatch):
    class FakeResponse:
        status_code = 500
        text = "rpc error"

    monkeypatch.setattr(yukari.requests, "post", lambda *args, **kwargs: FakeResponse())

    with pytest.raises(yukari.LLMServerError, match="500 rpc error"):
        yukari.call_llm([{"role": "user", "content": "hi"}])
