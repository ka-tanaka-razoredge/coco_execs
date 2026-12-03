"""configurations/ を読み込む(system prompt の本文と変換例)。会話の組み立ては agent.py で行う。"""

import json
import logging
from pathlib import Path


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent.parent / "configurations"
PROMPT_FILE = CONFIGURATIONS_DIR / "HIDEKO.md"
RULES_DIR = CONFIGURATIONS_DIR / "rules"
KNOWLEDGE_DIR = CONFIGURATIONS_DIR / "knowledge"
EXAMPLES_FILE = KNOWLEDGE_DIR / "examples.json"

# Zone.Identifier などの付属ファイルを読まないよう、拡張子で絞る
KNOWLEDGE_SUFFIXES = {".md", ".json", ".yaml", ".yml"}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError as error:
        logger.warning("Skipping unreadable Hideko configuration %s: %s", path, error)
        return ""


def _section(path: Path) -> str:
    text = _read_text(path)
    if not text:
        return ""
    return f"<!-- {path.relative_to(CONFIGURATIONS_DIR).as_posix()} -->\n{text}"


def _configuration_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.rglob("*")
        if path.is_file() and path.suffix in KNOWLEDGE_SUFFIXES and path != EXAMPLES_FILE
    )


def load_examples() -> list[dict]:
    if not EXAMPLES_FILE.is_file():
        return []
    try:
        examples = json.loads(EXAMPLES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        logger.warning("Skipping invalid Hideko examples %s: %s", EXAMPLES_FILE, error)
        return []
    return [
        example
        for example in examples
        if isinstance(example, dict) and isinstance(example.get("input"), str) and "output" in example
    ]


def build_system_prompt() -> str:
    sections = [_section(PROMPT_FILE)]
    sections += [_section(path) for path in _configuration_files(RULES_DIR)]
    sections += [_section(path) for path in _configuration_files(KNOWLEDGE_DIR)]
    return "\n\n".join(section for section in sections if section)
