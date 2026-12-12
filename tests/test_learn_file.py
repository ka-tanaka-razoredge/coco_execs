from pathlib import Path

import pytest
from PIL import Image, ImageDraw

import coco


@pytest.fixture
def knowledge_dir(tmp_path, monkeypatch):
    directory = tmp_path / "knowledge"
    monkeypatch.setattr(coco, "KNOWLEDGE_DIR", directory)
    coco._learned_file_cache.clear()
    return directory


@pytest.fixture
def allowed_dir(tmp_path, monkeypatch):
    directory = tmp_path / "allowed"
    directory.mkdir()
    monkeypatch.setattr(coco, "LEARN_FILE_ALLOWED_DIRS", [directory])
    return directory


def make_image_pdf(path: Path, text: str) -> None:
    image = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(image).text((20, 80), text, fill="black", font_size=40)
    image.save(path)


def test_parse_learn_file_command_keeps_spaces_in_path():
    command = coco.parse_learn_command("/learn file manual intro /var/tmp/a b/Screen shot.pdf")

    assert command == {
        "action": "file",
        "category": "manual",
        "key": "intro",
        "path": "/var/tmp/a b/Screen shot.pdf",
    }


def test_learn_file_rejects_path_outside_allowed_dirs(allowed_dir, tmp_path):
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.4")

    result = coco.handle_learn_command(
        {"action": "file", "category": "c", "key": "k", "path": str(outside)}
    )

    assert result["status"] == "error"
    assert "読み込めるのは" in result["answer"]


def test_learn_file_rejects_traversal(allowed_dir, tmp_path):
    (tmp_path / "secret.pdf").write_bytes(b"%PDF-1.4")

    with pytest.raises(ValueError):
        coco.resolve_learn_file(str(allowed_dir / ".." / "secret.pdf"))


def test_learn_file_rejects_non_pdf(allowed_dir):
    text_file = allowed_dir / "note.txt"
    text_file.write_text("x")

    with pytest.raises(ValueError, match="PDFではありません"):
        coco.resolve_learn_file(str(text_file))


def test_learn_file_job_ocrs_pdf_and_writes_yaml_and_markdown(knowledge_dir, allowed_dir):
    pdf_path = allowed_dir / "scan page.pdf"
    make_image_pdf(pdf_path, "HELLO COCO LEARN")

    coco.learn_jobs["manual/intro"] = {"state": "queued", "started_at": 0}
    coco._run_learn_job(
        "manual/intro", "manual", "intro", str(pdf_path), lambda: coco._read_pdf_file(pdf_path)
    )

    status = coco.format_learn_status()
    job = coco.learn_jobs.pop("manual/intro")
    assert "Markdown:" in status
    assert job["state"] == "done", job
    assert job["ocr_pages"] == 1

    markdown = Path(job["markdown_path"]).read_text(encoding="utf-8")
    assert markdown.startswith(coco.LEARN_MARKDOWN_MARKER)
    assert "## p.1" in markdown
    assert "HELLO" in markdown

    assert (knowledge_dir / "learned" / "manual.yaml").exists()


def test_rag_reads_markdown_notes_but_skips_learn_ocr_markdown(knowledge_dir):
    learned = knowledge_dir / "learned"
    learned.mkdir(parents=True)
    (learned / "note.md").write_text(
        "# ノート\n\n## 縄の基本\n縄は二重に折り返して使う\n\n## 安全\nきつく縛らない\n",
        encoding="utf-8",
    )
    (learned / "manual_intro.md").write_text(
        f"{coco.LEARN_MARKDOWN_MARKER}\n# manual/intro\n\n## p.1\nOCR text\n",
        encoding="utf-8",
    )

    documents = coco.load_learned_knowledge()

    assert [document["content"] for document in documents] == [
        "[縄の基本] 縄は二重に折り返して使う",
        "[安全] きつく縛らない",
    ]
    assert all(document["_source"] == "learned/note.md" for document in documents)
    assert coco.score_knowledge("縄の折り返し方は?", documents)[0]["content"].startswith("[縄の基本]")


def test_markdown_passages_fit_prompt_limit(knowledge_dir):
    learned = knowledge_dir / "learned"
    learned.mkdir(parents=True)
    (learned / "long.md").write_text("## 見出し\n" + "あ" * 2000 + "\n", encoding="utf-8")

    documents = coco.load_learned_knowledge()

    assert len(documents) > 1
    assert all(len(document["content"]) <= coco.LEARN_CHUNK_CHARS for document in documents)
