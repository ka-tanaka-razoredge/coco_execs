import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import coco


class RootMarkdownKnowledgeTests(unittest.TestCase):
    """knowledge 直下の *.md (memory.md など) も RAG で読む。"""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.knowledge_dir = Path(self.directory.name) / "knowledge"
        (self.knowledge_dir / "learned").mkdir(parents=True)
        (self.knowledge_dir / "sub").mkdir()
        patcher = patch.object(coco, "KNOWLEDGE_DIR", self.knowledge_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        coco._root_markdown_cache.clear()

    def test_memory_entries_are_split_per_heading(self) -> None:
        (self.knowledge_dir / "memory.md").write_text(
            "## 2026-12-14T02:37:02\n村下 孝蔵『稚内から』\n\n## 2026-12-02T16:08:18\n497,060 * 0.82\n",
            encoding="utf-8",
        )
        documents = coco.load_root_markdown_knowledge()
        self.assertEqual(
            [doc["content"] for doc in documents],
            ["[2026-12-14T02:37:02] 村下 孝蔵『稚内から』", "[2026-12-02T16:08:18] 497,060 * 0.82"],
        )
        self.assertEqual({doc["_source"] for doc in documents}, {"knowledge/memory.md"})

    def test_load_local_knowledge_includes_root_markdown(self) -> None:
        (self.knowledge_dir / "memory.md").write_text("## t\n稚内から\n", encoding="utf-8")
        scored = coco.score_knowledge("稚内から", coco.load_local_knowledge())
        self.assertIn("knowledge/memory.md", [doc["_source"] for doc in scored])

    def test_subdirectories_and_learned_are_not_read(self) -> None:
        (self.knowledge_dir / "sub" / "note.md").write_text("sub\n", encoding="utf-8")
        (self.knowledge_dir / "learned" / "x.md").write_text("learned\n", encoding="utf-8")
        self.assertEqual(coco.load_root_markdown_knowledge(), [])

    def test_root_txt_and_html_are_read(self) -> None:
        (self.knowledge_dir / "note.txt").write_text("テキストのメモ\n", encoding="utf-8")
        (self.knowledge_dir / "page.html").write_text(
            "<html><head><style>p{color:red}</style><script>var x;</script></head>"
            "<body><h2>見出し</h2><p>本文 &amp; 説明</p></body></html>",
            encoding="utf-8",
        )
        (self.knowledge_dir / "ignored.json").write_text("{}", encoding="utf-8")
        contents = {doc["_source"]: doc["content"] for doc in coco.load_root_markdown_knowledge()}
        self.assertEqual(
            contents,
            {"knowledge/note.txt": "テキストのメモ", "knowledge/page.html": "[見出し] 本文 & 説明"},
        )

    def test_tool_knowledge_text_files_are_read_recursively(self) -> None:
        tool_dir = Path(self.directory.name) / "tool" / "knowledge"
        (tool_dir / "sub").mkdir(parents=True)
        (tool_dir / "a.md").write_text("# 電気代\ntepco\n", encoding="utf-8")
        (tool_dir / "sub" / "b.txt").write_text("txt\n", encoding="utf-8")
        (tool_dir / "sub" / "c.html").write_text("<p>html</p>", encoding="utf-8")
        (tool_dir / "d.yaml").write_text("x: 1\n", encoding="utf-8")
        with patch.object(coco, "_tool_knowledge_dirs", return_value=(tool_dir,)):
            contents = sorted(doc["content"] for doc in coco.load_tool_text_knowledge())
            self.assertEqual(contents, ["[電気代] tepco", "html", "txt"])
            scored = coco.score_knowledge("電気代 tepco", coco.load_local_knowledge())
        self.assertIn("[電気代] tepco", [doc.get("content") for doc in scored])

    def test_reloads_after_store(self) -> None:
        path = self.knowledge_dir / "memory.md"
        path.write_text("## a\nfirst\n", encoding="utf-8")
        self.assertEqual(len(coco.load_root_markdown_knowledge()), 1)
        coco.prepend_memory(path, "second")
        contents = [doc["content"] for doc in coco.load_root_markdown_knowledge()]
        self.assertTrue(any("second" in content for content in contents))


if __name__ == "__main__":
    unittest.main()
