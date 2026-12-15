"""configurations/ を読み込み、Sitri の system prompt の本文を作る。"""

import logging
from pathlib import Path


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent.parent / "configurations"
PROMPT_FILE = CONFIGURATIONS_DIR / "SITRI.md"
KNOWLEDGE_MODE_FILE = CONFIGURATIONS_DIR / "KNOWLEDGE_MODE.md"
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
        logger.warning("Skipping unreadable Sitri configuration %s: %s", path, error)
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


def _join(sections: list[str]) -> str:
    return "\n\n".join(section for section in sections if section)


def _knowledge_sections() -> list[str]:
    return [_section(path) for path in _configuration_files(KNOWLEDGE_DIR)]


def build_system_prompt() -> str:
    """Database pc を調べるとき (#query_pc) の system prompt: SITRI.md + rules/ + knowledge/。"""
    sections = [_section(PROMPT_FILE)]
    sections += [_section(path) for path in _configuration_files(RULES_DIR)]
    sections += _knowledge_sections()
    return _join(sections)


def build_knowledge_prompt() -> str:
    """knowledge だけで答えるとき (ツール指定なし) の system prompt: KNOWLEDGE_MODE.md + knowledge/。"""
    return _join([_section(KNOWLEDGE_MODE_FILE), *_knowledge_sections()])
