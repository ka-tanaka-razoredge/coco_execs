"""configurations/ を読み込み、Shiki の system prompt の本文を作る。"""

import logging
from pathlib import Path


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent.parent / "configurations"
PROMPT_FILE = CONFIGURATIONS_DIR / "SHIKI.md"
RULES_DIR = CONFIGURATIONS_DIR / "rules"
KNOWLEDGE_DIR = CONFIGURATIONS_DIR / "knowledge"

# Zone.Identifier などの付属ファイルを読まないよう、拡張子で絞る
CONFIGURATION_SUFFIXES = {".md", ".json", ".yaml", ".yml"}
# ディレクトリの説明用で、LLM に渡す内容ではない
SKIPPED_FILE_NAMES = {"README.md"}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError as error:
        logger.warning("Skipping unreadable Shiki configuration %s: %s", path, error)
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
        if path.is_file()
        and path.suffix in CONFIGURATION_SUFFIXES
        and path.name not in SKIPPED_FILE_NAMES
    )


def load_sections() -> list[tuple[Path, str]]:
    """プロンプトに入れるファイルと、その節の組 (SHIKI.md, rules/, knowledge/ の順)。空のファイルは入れない。"""
    paths = [PROMPT_FILE, *_configuration_files(RULES_DIR), *_configuration_files(KNOWLEDGE_DIR)]
    return [(path, section) for path in paths if (section := _section(path))]


def build_system_prompt(sections: list[tuple[Path, str]] | None = None) -> str:
    if sections is None:
        sections = load_sections()
    return "\n\n".join(section for _, section in sections)
