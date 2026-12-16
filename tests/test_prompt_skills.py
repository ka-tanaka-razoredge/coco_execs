"""Tests for prompt skills (.coco/skills/<name>/SKILL.md with a trigger)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import coco
import prompt_skills
from prompt_skills import load_prompt_skills, match_prompt_skill


def write_skill(root: Path, dir_name: str, text: str, file_name: str = "SKILL.md") -> None:
    directory = root / dir_name
    directory.mkdir()
    (directory / file_name).write_text(text, encoding="utf-8")


def test_loads_only_skills_with_trigger(tmp_path):
    write_skill(tmp_path, "tr", '---\nname: tr\ntrigger: "/2en"\n---\n\nTranslate.\n')
    write_skill(tmp_path, "plain", "---\nname: plain\n---\n\nNo trigger.\n")
    write_skill(tmp_path, "lower", '---\ntrigger: "/x"\n---\nLower.\n', file_name="skill.md")
    write_skill(tmp_path, "broken", '---\ntrigger: [\n---\nBody\n')

    skills = {s.name: s for s in load_prompt_skills(tmp_path)}

    assert set(skills) == {"tr", "lower"}
    assert skills["tr"].triggers == ("/2en",)
    assert skills["tr"].prompt == "Translate."


def test_match_strips_trigger_and_prefers_longest(tmp_path):
    write_skill(tmp_path, "a", '---\ntrigger: "/en"\n---\nA\n')
    write_skill(tmp_path, "b", '---\ntrigger: "/en us"\n---\nB\n')
    skills = load_prompt_skills(tmp_path)

    skill, _, text = match_prompt_skill("  /en こんにちは ", skills)
    assert skill.prompt == "A" and text == "こんにちは"

    skill, _, text = match_prompt_skill("/en us やあ", skills)
    assert skill.prompt == "B" and text == "やあ"

    assert match_prompt_skill("こんにちは /en", skills) is None


def test_trigger_must_end_at_whitespace_or_end(tmp_path):
    write_skill(tmp_path, "a", '---\ntrigger: "/2en"\n---\nA\n')
    skills = load_prompt_skills(tmp_path)

    assert match_prompt_skill("/2en\nこんにちは", skills)[2] == "こんにちは"
    assert match_prompt_skill("/2en", skills)[2] == ""
    assert match_prompt_skill("/2en: こんにちは", skills) is None
    assert match_prompt_skill("/2enx こんにちは", skills) is None


def test_missing_dir_returns_empty(tmp_path):
    assert load_prompt_skills(tmp_path / "nope") == []


def test_repo_has_no_slashless_2en_trigger():
    assert match_prompt_skill("2en: ありがとう") is None


def test_ask_routes_to_skill_without_tools(tmp_path, monkeypatch):
    write_skill(tmp_path, "tr", '---\nname: tr\ntrigger: "/2en"\n---\nTranslate.\n')
    monkeypatch.setattr(prompt_skills, "SKILLS_DIR", tmp_path)
    calls = []

    def fake_llm(messages, tools=None):
        calls.append((messages, tools))
        return {"choices": [{"message": {"role": "assistant", "content": "Thanks /θæŋks/"}}]}

    monkeypatch.setattr(coco, "call_llm", fake_llm)

    result = coco.ask(coco.AskRequest(query="/2en ありがとう"))

    assert result == {"skill": "tr", "answer": "Thanks /θæŋks/"}
    messages, tools = calls[0]
    assert tools is None
    assert messages == [
        {"role": "system", "content": "Translate."},
        {"role": "user", "content": "ありがとう"},
    ]


def test_ask_empty_skill_input(tmp_path, monkeypatch):
    write_skill(tmp_path, "tr", '---\nname: tr\ntrigger: "/2en"\n---\nTranslate.\n')
    monkeypatch.setattr(prompt_skills, "SKILLS_DIR", tmp_path)
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/2en   "))

    assert result["status"] == "error"


def test_triggers_list_keeps_trigger_for_llm(tmp_path, monkeypatch):
    write_skill(
        tmp_path,
        "cmds",
        '---\nname: cmds\ntriggers: ["/2en", "/2jp", "", 3]\n---\nCommands.\n',
    )
    monkeypatch.setattr(prompt_skills, "SKILLS_DIR", tmp_path)
    calls = []

    def fake_llm(messages, tools=None):
        calls.append(messages)
        return {"choices": [{"message": {"role": "assistant", "content": "独善的な"}}]}

    monkeypatch.setattr(coco, "call_llm", fake_llm)

    skill = load_prompt_skills(tmp_path)[0]
    assert skill.triggers == ("/2en", "/2jp")

    result = coco.ask(coco.AskRequest(query="/2jp sanctimonious"))

    assert result == {"skill": "cmds", "answer": "独善的な"}
    assert calls[0][1] == {"role": "user", "content": "/2jp sanctimonious"}


def test_triggers_empty_input_names_matched_trigger(tmp_path, monkeypatch):
    write_skill(tmp_path, "cmds", '---\ntriggers: ["/2en", "/hswp"]\n---\nCommands.\n')
    monkeypatch.setattr(prompt_skills, "SKILLS_DIR", tmp_path)
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/hswp  "))

    assert result["status"] == "error"
    assert "/hswp" in result["answer"]


def test_repo_personal_language_commands_are_registered():
    for query in ("/2en ありがとう", "/2jp thanks", "/hswp thanks"):
        skill, trigger, _ = match_prompt_skill(query)
        assert skill.name == "personal-language-commands"
        assert query.startswith(trigger)


def test_handler_skill_needs_no_body(tmp_path):
    write_skill(tmp_path, "h", '---\nname: h\ntrigger: "/h"\nhandler: learn\n---\n')
    skill = load_prompt_skills(tmp_path)[0]
    assert skill.handler == "learn"


def test_repo_learn_skill_is_registered():
    skill, trigger, _ = match_prompt_skill("/learn status")
    assert skill.name == "learn"
    assert skill.handler == "learn"
    assert trigger == "/learn"


def test_ask_learn_runs_handler_without_llm(monkeypatch):
    saved = []
    monkeypatch.setattr(coco, "save_learning", lambda *args: saved.append(args) or "x.yaml")
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/learn preferences language 日本語"))

    assert result["status"] == "success"
    assert saved == [("preferences", "language", "日本語", None)]


def test_lean_is_not_a_learn_command():
    assert coco.parse_learn_command("/lean preferences language 日本語") is None
    assert match_prompt_skill("/lean preferences language 日本語") is None


def test_unknown_handler_returns_error(tmp_path, monkeypatch):
    write_skill(tmp_path, "x", '---\nname: x\ntrigger: "/x"\nhandler: nope\n---\n')
    monkeypatch.setattr(prompt_skills, "SKILLS_DIR", tmp_path)
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/x hi"))

    assert result["status"] == "error"
    assert "nope" in result["answer"]


def test_slashcommands_lists_triggers_and_descriptions(tmp_path, monkeypatch):
    write_skill(tmp_path, "t", '---\ndescription: Tools.\ntrigger: "/tools"\nhandler: tools\n---\n')
    write_skill(tmp_path, "c", '---\ndescription: Commands.\ntriggers: ["/2en", "/2jp"]\n---\nC\n')
    write_skill(tmp_path, "n", '---\ntrigger: "/nodesc"\n---\nN\n')
    write_skill(tmp_path, "s", '---\ntrigger: "/slashcommands"\nhandler: slashcommands\n---\n')
    monkeypatch.setattr(prompt_skills, "SKILLS_DIR", tmp_path)
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    result = coco.ask(coco.AskRequest(query="/slashcommands"))

    assert result["status"] == "success"
    assert result["answer"].splitlines() == [
        "/2en, /2jp — Commands.",
        "/nodesc",
        "/slashcommands",
        "/tools — Tools.",
    ]


def test_repo_store_and_slashcommands_skills_are_registered():
    for query, name in (("/store メモ", "store"), ("/slashcommands", "slashcommands")):
        skill, _, _ = match_prompt_skill(query)
        assert skill.name == name
        assert skill.handler == name
        assert skill.description


def test_ask_store_runs_handler_without_llm(monkeypatch):
    saved = []
    monkeypatch.setattr(coco, "prepend_memory", lambda path, content: saved.append(content))
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))

    assert coco.ask(coco.AskRequest(query="/store 今日は晴れ"))["status"] == "success"
    assert coco.ask(coco.AskRequest(query="/store"))["answer"] == coco.STORE_USAGE
    assert saved == ["今日は晴れ"]
