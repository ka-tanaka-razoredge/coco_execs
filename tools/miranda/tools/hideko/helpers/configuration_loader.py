"""configurations/ を読み込む(system prompt の本文と変換例)。会話の組み立ては agent.py で行う。

変換例は configurations/examples/ に1件1ファイル (*.json) で置く。ファイル名の順が既定の順。
ファイル名 (拡張子なし) が変換例の id になる。"pinned": true の例は、入力が何でも必ず LLM に渡す。
"inputs" は同じ出力になる言い方の配列 (1つ以上の文字列。まとめて1回で渡す入力ではなく、言い方の候補)。
会話には今回の入力にいちばん近い言い方を1つだけ入れる
(選ぶのは example_index.rank_examples。並べ替えられないときと pinned の例は先頭の言い方)。
"knowledge" は、その例を渡すときに一緒に渡す知識 (knowledge/on_demand/ のファイル名。拡張子なし) の配列 (任意)。

knowledge/on_demand/ は、必要なときだけ system prompt に足す知識。knowledge/ のほかのファイルと違い、常には入れない。
入れるのは、入力にそのファイルの keywords のどれかがあるときと、そのファイルを "knowledge" に書いた変換例を渡すとき
(組み立ては agent.py)。keywords はファイルの先頭に次の形で書く (なくてもよい。そのときは変換例からだけ入る):

    ---
    keywords: dcoml, DiscForDcoml
    ---
"""

import json
import logging
import re
from pathlib import Path


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent.parent / "configurations"
PROMPT_FILE = CONFIGURATIONS_DIR / "HIDEKO.md"
RULES_DIR = CONFIGURATIONS_DIR / "rules"
KNOWLEDGE_DIR = CONFIGURATIONS_DIR / "knowledge"
EXAMPLES_DIR = CONFIGURATIONS_DIR / "examples"
ON_DEMAND_DIR = KNOWLEDGE_DIR / "on_demand"

# Zone.Identifier などの付属ファイルを読まないよう、拡張子で絞る
KNOWLEDGE_SUFFIXES = {".md", ".json", ".yaml", ".yml"}

_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
# 英数字の keyword は、前後が英数字でないときだけ一致とする (Ms が Msg に当たらないように)
_WORD_CHAR = "A-Za-z0-9_"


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


def _configuration_files(directory: Path, exclude: Path | None = None) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.rglob("*")
        if path.is_file() and path.suffix in KNOWLEDGE_SUFFIXES
        and not (exclude is not None and path.is_relative_to(exclude))
    )


def load_examples() -> list[dict]:
    """変換例を {"id", "inputs", "input", "output", "pinned", "knowledge"} の並びで返す(ファイル名の順)。

    inputs はすべての言い方。input は会話に入れる言い方で、ここでは先頭。
    knowledge は一緒に渡す knowledge/on_demand/ の id の配列 (書いていなければ空)。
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
        knowledge = example.get("knowledge", [])
        if not (isinstance(knowledge, list) and all(isinstance(name, str) for name in knowledge)):
            logger.warning("Ignoring Hideko example knowledge that is not a list of strings: %s", path)
            knowledge = []
        examples.append({
            "id": path.stem,
            "inputs": inputs,
            "input": inputs[0],
            "output": example["output"],
            "pinned": example.get("pinned") is True,
            "knowledge": knowledge,
        })
    return examples


def load_on_demand_knowledge() -> list[dict]:
    """knowledge/on_demand/ の知識を {"id", "keywords", "section"} の並びで返す(ファイル名の順)。

    section は system prompt に足す本文 (先頭の keywords の行は除き、出どころのコメントを付けたもの)。
    """
    if not ON_DEMAND_DIR.is_dir():
        return []
    items = []
    for path in sorted(ON_DEMAND_DIR.glob("*.md")):
        text = _read_text(path)
        keywords = []
        front_matter = _FRONT_MATTER.match(text)
        if front_matter:
            text = text[front_matter.end():].strip()
            for line in front_matter.group(1).splitlines():
                key, _, value = line.partition(":")
                if key.strip() == "keywords":
                    keywords = [word.strip() for word in value.split(",") if word.strip()]
        if not text:
            continue
        items.append({
            "id": path.stem,
            "keywords": keywords,
            "section": f"<!-- knowledge/on_demand/{path.name} -->\n{text}",
        })
    return items


def mentions(text: str, keywords: list[str]) -> bool:
    """text に keywords のどれかがあるか(大文字小文字は問わない)。英数字の語は、語の一部としての出現を数えない。"""
    for keyword in keywords:
        if keyword.isascii():
            pattern = rf"(?<![{_WORD_CHAR}]){re.escape(keyword)}(?![{_WORD_CHAR}])"
            if re.search(pattern, text, re.IGNORECASE):
                return True
        elif keyword.lower() in text.lower():
            return True
    return False


def build_system_prompt() -> str:
    """常に渡す system prompt (knowledge/on_demand/ は入れない。足すのは agent.build_messages)。"""
    sections = [_section(PROMPT_FILE)]
    sections += [_section(path) for path in _configuration_files(RULES_DIR)]
    sections += [_section(path) for path in _configuration_files(KNOWLEDGE_DIR, exclude=ON_DEMAND_DIR)]
    return "\n\n".join(section for section in sections if section)
