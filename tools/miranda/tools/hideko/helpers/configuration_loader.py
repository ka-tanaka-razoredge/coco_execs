"""configurations/ を読み込む(system prompt の本文と変換例)。会話の組み立ては agent.py で行う。

変換例は configurations/examples/ に1件1ファイル (*.json) で置く。ファイル名の順が既定の順。
ファイル名 (拡張子なし) が変換例の id になる。"pinned": true の例は、入力が何でも必ず LLM に渡す。
"inputs" は同じ出力になる言い方の配列 (1つ以上の文字列。まとめて1回で渡す入力ではなく、言い方の候補)。
会話には今回の入力にいちばん近い言い方を1つだけ入れる
(選ぶのは example_index.rank_examples。並べ替えられないときと pinned の例は先頭の言い方)。
"""

import json
import logging
from pathlib import Path


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent.parent / "configurations"
PROMPT_FILE = CONFIGURATIONS_DIR / "HIDEKO.md"
RULES_DIR = CONFIGURATIONS_DIR / "rules"
KNOWLEDGE_DIR = CONFIGURATIONS_DIR / "knowledge"
EXAMPLES_DIR = CONFIGURATIONS_DIR / "examples"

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
        if path.is_file() and path.suffix in KNOWLEDGE_SUFFIXES
    )


def load_examples() -> list[dict]:
    """変換例を {"id", "inputs", "input", "output", "pinned"} の並びで返す(ファイル名の順)。

    inputs はすべての言い方。input は会話に入れる言い方で、ここでは先頭。
    """
    if not EXAMPLES_DIR.is_dir():
        return []
    examples = []
    for path in sorted(EXAMPLES_DIR.glob("*.json")):
        try:
            example = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            logger.warning("Skipping invalid Hideko example %s: %s", path, error)
            continue
        inputs = example.get("inputs") if isinstance(example, dict) else None
        if not (isinstance(inputs, list) and inputs and all(isinstance(text, str) for text in inputs)
                and "output" in example):
            logger.warning("Skipping Hideko example without inputs (a list of strings) / output: %s", path)
            continue
        examples.append({
            "id": path.stem,
            "inputs": inputs,
            "input": inputs[0],
            "output": example["output"],
            "pinned": example.get("pinned") is True,
        })
    return examples


def build_system_prompt() -> str:
    sections = [_section(PROMPT_FILE)]
    sections += [_section(path) for path in _configuration_files(RULES_DIR)]
    sections += [_section(path) for path in _configuration_files(KNOWLEDGE_DIR)]
    return "\n\n".join(section for section in sections if section)
