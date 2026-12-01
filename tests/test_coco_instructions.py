"""Tests for loading Coco's own instructions from .coco/COCO.md."""

import coco


def test_instructions_come_first_in_chat_system_prompt(tmp_path, monkeypatch):
    path = tmp_path / "COCO.md"
    path.write_text("You are Coco.\r\n\r\n## Language\r\nReply in Japanese.\r\n", encoding="utf-8")
    monkeypatch.setattr(coco, "COCO_INSTRUCTIONS_PATH", path)

    content = coco.rag_messages("hello", [])[0]["content"]

    assert content.startswith("You are Coco.")
    assert "Reply in Japanese." in content
    assert "Retrieved knowledge:" in content


def test_edits_apply_without_restart(tmp_path, monkeypatch):
    path = tmp_path / "COCO.md"
    monkeypatch.setattr(coco, "COCO_INSTRUCTIONS_PATH", path)

    path.write_text("First version.", encoding="utf-8")
    assert coco.load_coco_instructions() == "First version."

    path.write_text("Second version.", encoding="utf-8")
    assert coco.load_coco_instructions() == "Second version."


def test_missing_or_empty_file_adds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(coco, "COCO_INSTRUCTIONS_PATH", tmp_path / "missing.md")
    assert coco.rag_messages("hello", [])[0]["content"].startswith("Answer using")

    empty = tmp_path / "COCO.md"
    empty.write_text("  \n", encoding="utf-8")
    monkeypatch.setattr(coco, "COCO_INSTRUCTIONS_PATH", empty)
    assert coco.rag_messages("hello", [])[0]["content"].startswith("Answer using")


def test_repo_coco_md_is_loaded():
    assert coco.load_coco_instructions().startswith("You are Coco")
