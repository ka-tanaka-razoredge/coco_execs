"""Tests for /knowledge [agent]: the knowledge files each agent has loaded."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import coco
import prompt_skills
from prompt_skills import match_prompt_skill
from tools.shiki import agent as shiki
from tools.shiki.helpers import configuration_loader as shiki_loader


def no_llm(monkeypatch):
    monkeypatch.setattr(coco, "call_llm", lambda *a, **k: (_ for _ in ()).throw(AssertionError))


def lines(result):
    return result["answer"].splitlines()


def test_repo_knowledge_skill_is_registered():
    skill, _, _ = match_prompt_skill("/knowledge shiki")
    assert skill.name == "knowledge"
    assert skill.handler == "knowledge"
    assert skill.description


def test_coco_lists_coco_md_and_skill_files_without_llm(tmp_path, monkeypatch):
    coco_dir = tmp_path / ".coco"
    skills_dir = coco_dir / "skills"
    (skills_dir / "a").mkdir(parents=True)
    (skills_dir / "a" / "SKILL.md").write_text('---\ntrigger: "/a"\n---\nA\n', encoding="utf-8")
    (skills_dir / "k").mkdir()
    (skills_dir / "k" / "SKILL.md").write_text(
        '---\ntrigger: "/knowledge"\nhandler: knowledge\n---\n', encoding="utf-8"
    )
    # trigger のない SKILL.md はスキルとして読み込まれないので、一覧にも出ない
    (skills_dir / "plain").mkdir()
    (skills_dir / "plain" / "SKILL.md").write_text("---\nname: plain\n---\nP\n", encoding="utf-8")
    (coco_dir / "COCO.md").write_text("あなたは Coco", encoding="utf-8")
    monkeypatch.setattr(prompt_skills, "SKILLS_DIR", skills_dir)
    monkeypatch.setattr(coco, "COCO_INSTRUCTIONS_PATH", coco_dir / "COCO.md")
    no_llm(monkeypatch)

    for query in ("/knowledge", "/knowledge coco", "/knowledge Coco"):
        result = coco.ask(coco.AskRequest(query=query))
        assert result["status"] == "success"
        assert result["skill"] == "knowledge"
        assert lines(result) == [
            "Coco が読み込んだ知識ファイル (3 件):",
            f"- {coco_dir / 'COCO.md'}",
            f"- {skills_dir / 'a' / 'SKILL.md'}",
            f"- {skills_dir / 'k' / 'SKILL.md'}",
        ]


def test_symlinks_are_shown_where_the_agent_read_them(tmp_path, monkeypatch):
    # shiki の knowledge/00000100.md のように、リンク先ではなくリンクの場所を見せる
    target = tmp_path / "documents" / "target.md"
    target.parent.mkdir()
    target.write_text("t", encoding="utf-8")
    link = tmp_path / "knowledge" / "link.md"
    link.parent.mkdir()
    link.symlink_to(target)
    monkeypatch.setattr(coco, "KNOWLEDGE_FILE_LISTERS", {"x": lambda: [link]})

    assert lines(coco.run_knowledge_skill("/knowledge x")) == [
        "X が読み込んだ知識ファイル (1 件):",
        f"- {link}",
    ]


def test_coco_skips_empty_coco_md(tmp_path, monkeypatch):
    (tmp_path / "COCO.md").write_text("  \n", encoding="utf-8")
    monkeypatch.setattr(coco, "COCO_INSTRUCTIONS_PATH", tmp_path / "COCO.md")
    monkeypatch.setattr(prompt_skills, "SKILLS_DIR", tmp_path / "none")

    assert coco.list_coco_knowledge_files() == []
    assert lines(coco.run_knowledge_skill("/knowledge")) == ["Coco が読み込んだ知識ファイル (0 件): なし"]


def test_repo_coco_files_are_relative_to_coco_execs():
    answer = lines(coco.run_knowledge_skill("/knowledge"))
    assert "- .coco/COCO.md" in answer
    assert "- .coco/skills/knowledge-files/SKILL.md" in answer


def test_shiki_lists_the_files_in_its_system_prompt():
    files = [path.relative_to(shiki_loader.CONFIGURATIONS_DIR).as_posix() for path in shiki.list_knowledge_files()]

    assert files[0] == "SHIKI.md"
    assert "rules/wiki_it.md" in files
    # README.md はディレクトリの説明なのでプロンプトに入れない。一覧にも出さない
    assert "knowledge/README.md" not in files
    # 一覧とプロンプトが同じファイルからできている
    for file in files:
        assert f"<!-- {file} -->" in shiki.ShikiAgent.system_prompt


def test_shiki_load_sections_skips_empty_files(tmp_path, monkeypatch):
    (tmp_path / "SHIKI.md").write_text("あなたは Shiki", encoding="utf-8")
    (tmp_path / "rules").mkdir()
    (tmp_path / "rules" / "empty.md").write_text("", encoding="utf-8")
    (tmp_path / "knowledge").mkdir()
    (tmp_path / "knowledge" / "k.yaml").write_text("a: 1", encoding="utf-8")
    (tmp_path / "knowledge" / "k.md:Zone.Identifier").write_text("x", encoding="utf-8")
    monkeypatch.setattr(shiki_loader, "CONFIGURATIONS_DIR", tmp_path)
    monkeypatch.setattr(shiki_loader, "PROMPT_FILE", tmp_path / "SHIKI.md")
    monkeypatch.setattr(shiki_loader, "RULES_DIR", tmp_path / "rules")
    monkeypatch.setattr(shiki_loader, "KNOWLEDGE_DIR", tmp_path / "knowledge")

    sections = shiki_loader.load_sections()

    assert [path.name for path, _ in sections] == ["SHIKI.md", "k.yaml"]
    assert shiki_loader.build_system_prompt(sections) == (
        "<!-- SHIKI.md -->\nあなたは Shiki\n\n<!-- knowledge/k.yaml -->\na: 1"
    )


def test_shiki_via_slash_command(monkeypatch):
    no_llm(monkeypatch)
    result = coco.ask(coco.AskRequest(query="/knowledge shiki"))

    assert result["status"] == "success"
    assert lines(result)[0] == f"Shiki が読み込んだ知識ファイル ({len(shiki.list_knowledge_files())} 件):"
    assert "- tools/shiki/configurations/SHIKI.md" in lines(result)
    assert "- tools/shiki/configurations/rules/wiki_it.md" in lines(result)


def test_unknown_agent_returns_usage(monkeypatch):
    no_llm(monkeypatch)
    result = coco.ask(coco.AskRequest(query="/knowledge nobody"))

    assert result["status"] == "error"
    assert "agent 'nobody' はありません。" in result["answer"]
    assert "使える agent: coco, shiki" in result["answer"]
