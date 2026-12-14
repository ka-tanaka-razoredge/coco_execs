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

    def test_reloads_after_store(self) -> None:
        path = self.knowledge_dir / "memory.md"
        path.write_text("## a\nfirst\n", encoding="utf-8")
        self.assertEqual(len(coco.load_root_markdown_knowledge()), 1)
        coco.prepend_memory(path, "second")
        contents = [doc["content"] for doc in coco.load_root_markdown_knowledge()]
        self.assertTrue(any("second" in content for content in contents))


if __name__ == "__main__":
    unittest.main()
