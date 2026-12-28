"""Tests for the user's glossary (glossary.py) and its use at Coco's entry (coco._ask)."""

import pytest

import coco
import glossary


ENTRIES = glossary.parse_glossary("# 用語集\n説明の行\n- 見繕う: ふさわしいものを選んで揃える\n- Kadenz: 楽曲の終止形\n")


def test_parse_reads_only_entry_lines():
    assert {entry["term"] for entry in ENTRIES} == {"見繕う", "Kadenz"}
    assert glossary.parse_glossary("- 全角コロン：意味")[0] == {"term": "全角コロン", "meaning": "意味"}


@pytest.mark.parametrize(
    "text, expected",
    [
        ("お茶菓子を見繕ってください", "お茶菓子を見繕ってください（見繕う: ふさわしいものを選んで揃える）"),
        ("見繕った品", "見繕った（見繕う: ふさわしいものを選んで揃える）品"),
        ("3つ見繕う。", "3つ見繕う（見繕う: ふさわしいものを選んで揃える）。"),
    ],
)
def test_conjugated_verbs_get_the_meaning(text, expected):
    assert glossary.annotate(text, ENTRIES) == expected


def test_word_without_okurigana_and_case_is_ignored():
    assert glossary.annotate("brief about kadenz", ENTRIES) == "brief about kadenz（Kadenz: 楽曲の終止形）"


def test_only_first_occurrence_and_only_once():
    once = glossary.annotate("見繕って、また見繕う", ENTRIES)

    assert once.count("（見繕う:") == 1
    # 添えた後の文をもう一度通しても、二重に添えない
    assert glossary.annotate(once, ENTRIES) == once


def test_text_without_terms_is_unchanged():
    assert glossary.annotate("Sportとは何か", ENTRIES) == "Sportとは何か"


def test_missing_glossary_file_means_no_change(tmp_path):
    assert glossary.load_glossary(tmp_path / "none.md") == []
    assert glossary.annotate("見繕って", glossary.load_glossary(tmp_path / "none.md")) == "見繕って"


def test_glossary_file_is_reread_when_changed(tmp_path):
    path = tmp_path / "glossary.md"
    path.write_text("- 見繕う: 選ぶ\n", encoding="utf-8")
    assert glossary.load_glossary(path)[0]["meaning"] == "選ぶ"

    path.write_text("- 見繕う: 選んで揃える\n", encoding="utf-8")
    import os

    os.utime(path, (1, 2))  # 書き込みが同じ時刻に収まっても、読み直させる
    assert glossary.load_glossary(path)[0]["meaning"] == "選んで揃える"


class Stop(Exception):
    pass


def test_ask_annotates_every_input_before_anything_else(tmp_path, monkeypatch):
    path = tmp_path / "glossary.md"
    path.write_text("- 見繕う: ふさわしいものを選んで揃える\n", encoding="utf-8")
    monkeypatch.setattr(glossary, "GLOSSARY_FILE", path)
    seen = []

    def fake_match_prompt_skill(query):
        seen.append(query)
        raise Stop

    monkeypatch.setattr(coco, "match_prompt_skill", fake_match_prompt_skill)

    for query in ("お茶菓子を見繕って", "/tools yukari #search_knowledge_on_demand smash の実例を見繕って"):
        with pytest.raises(Stop):
            coco._ask(coco.AskRequest(query=query))

    assert seen == [
        "お茶菓子を見繕って（見繕う: ふさわしいものを選んで揃える）",
        "/tools yukari #search_knowledge_on_demand smash の実例を見繕って（見繕う: ふさわしいものを選んで揃える）",
    ]
