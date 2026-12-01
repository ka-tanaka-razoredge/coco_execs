import re

import pytest

import coco
import memory_store
from memory_store import parse_store_command, prepend_memory

HEADING = re.compile(r"^## \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$", re.MULTILINE)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("/store 今日は晴れ", "今日は晴れ"),
        ("/store: 今日は晴れ", "今日は晴れ"),
        ("  /store 1行目\n2行目  ", "1行目\n2行目"),
        ("/store", ""),
        ("/store:", ""),
        ("/storex abc", None),
        ("今日は /store しない", None),
        ("/learn a b c", None),
    ],
)
def test_parse_store_command(query, expected):
    assert parse_store_command(query) == expected


def entries(path):
    text = path.read_text(encoding="utf-8")
    assert HEADING.match(text)
    return [body.strip() for body in HEADING.split(text)[1:]]


def test_prepend_memory_puts_newest_first(tmp_path):
    path = tmp_path / "knowledge" / "memory.md"
    prepend_memory(path, "一件目")
    prepend_memory(path, "二件目\n複数行")
    prepend_memory(path, "三件目")
    assert entries(path) == ["三件目", "二件目\n複数行", "一件目"]


@pytest.mark.parametrize("chunk", [memory_store._COPY_CHUNK, 40])
def test_prepend_memory_deletes_oldest_entries_over_limit(tmp_path, monkeypatch, chunk):
    monkeypatch.setattr(memory_store, "_COPY_CHUNK", chunk)
    path = tmp_path / "memory.md"
    for index in range(50):
        prepend_memory(path, f"entry-{index:02d} " + "x" * 50, max_bytes=1000)
        assert path.stat().st_size <= 1000

    numbers = [int(body[6:8]) for body in entries(path)]
    # 新しい記録から連続して残り、古いものから消えている
    assert numbers[0] == 49
    assert numbers == list(range(49, 49 - len(numbers), -1))
    assert len(numbers) == 1000 // len(f"## 2026-12-01T00:00:00\nentry-00 {'x' * 50}\n\n")


def test_prepend_memory_keeps_single_entry_larger_than_limit(tmp_path):
    path = tmp_path / "memory.md"
    prepend_memory(path, "old", max_bytes=100)
    prepend_memory(path, "y" * 500, max_bytes=100)
    assert entries(path) == ["y" * 500]


def test_ask_store_command(tmp_path, monkeypatch):
    monkeypatch.setattr(coco, "KNOWLEDGE_DIR", tmp_path)
    coco.ask(coco.AskRequest(query="/store 牛乳を買う"))
    result = coco.ask(coco.AskRequest(query="/store: 卵を買う"))
    assert result["status"] == "success"
    assert entries(tmp_path / "memory.md") == ["卵を買う", "牛乳を買う"]


def test_ask_store_command_without_content(tmp_path, monkeypatch):
    monkeypatch.setattr(coco, "KNOWLEDGE_DIR", tmp_path)
    result = coco.ask(coco.AskRequest(query="/store"))
    assert result["status"] == "error"
    assert not (tmp_path / "memory.md").exists()
