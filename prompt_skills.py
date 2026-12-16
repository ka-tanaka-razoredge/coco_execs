"""Prompt skills: saved prompts in .coco/skills/<name>/SKILL.md, run by a trigger prefix.

A SKILL.md becomes a prompt skill when its YAML frontmatter has a `trigger`
(one) or `triggers` (several):

    ---
    name: summarize
    description: ...
    trigger: "/sum"
    ---
    (body = system prompt)

    ---
    name: personal-language-commands
    triggers: ["/2en", "/2jp", "/hswp"]
    ---
    (body = system prompt describing every command)

An input matches a trigger when it starts with the trigger followed by
whitespace or the end of the input ("/2en text"), like a slash command:
"/2enx" and "/2en: text" do not match.

A matching input is sent to the LLM with the body as the system prompt.
With one trigger the user message is the rest of the input; with several,
the trigger is kept ("/2jp text") so the LLM knows which command was used.

A skill with a `handler` runs Python code registered under that name in
coco.SKILL_HANDLERS instead of the LLM; its body is only documentation:

    ---
    name: learn
    trigger: "/learn"
    handler: learn
    ---

Skills are re-read on every call, so adding or editing a SKILL.md needs no restart.
"""

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

SKILLS_DIR = Path(
    os.environ.get(
        "COCO_SKILLS_DIR",
        Path(__file__).resolve().parent / ".coco" / "skills",
    )
)
SKILL_FILE_NAMES = ("SKILL.md", "skill.md")


@dataclass(frozen=True)
class PromptSkill:
    name: str
    triggers: tuple[str, ...]
    prompt: str
    path: Path
    handler: str | None = None
    description: str = ""

    @property
    def keeps_trigger(self) -> bool:
        """Several commands share one prompt, so the LLM must see which one was used."""
        return len(self.triggers) > 1


def _triggers(meta: dict) -> tuple[str, ...]:
    values = [meta.get("trigger")]
    many = meta.get("triggers")
    if isinstance(many, list):
        values.extend(many)
    triggers = []
    for value in values:
        if isinstance(value, str) and value.strip() and value.strip() not in triggers:
            triggers.append(value.strip())
    return tuple(triggers)


def _split_frontmatter(text: str) -> tuple[dict, str] | None:
    if not text.startswith("---"):
        return None
    parts = text.split("\n---", 1)
    if len(parts) != 2:
        return None
    meta = yaml.safe_load(parts[0][3:]) or {}
    if not isinstance(meta, dict):
        return None
    body = parts[1].split("\n", 1)[1] if "\n" in parts[1] else ""
    return meta, body.strip()


def _skill_file(directory: Path) -> Path | None:
    for file_name in SKILL_FILE_NAMES:
        path = directory / file_name
        if path.is_file():
            return path
    return None


def load_prompt_skills(skills_dir: Path | None = None) -> list[PromptSkill]:
    skills_dir = Path(skills_dir or SKILLS_DIR)
    if not skills_dir.is_dir():
        return []

    skills = []
    for directory in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        path = _skill_file(directory)
        if path is None:
            continue
        try:
            parsed = _split_frontmatter(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
            logger.warning("Skipping invalid skill file %s: %s", path, error)
            continue
        if parsed is None:
            continue
        meta, body = parsed
        triggers = _triggers(meta)
        handler = meta.get("handler")
        handler = handler.strip() if isinstance(handler, str) and handler.strip() else None
        if not triggers or not (body or handler):
            continue
        description = meta.get("description")
        skills.append(
            PromptSkill(
                name=str(meta.get("name") or directory.name),
                triggers=triggers,
                prompt=body,
                path=path,
                handler=handler,
                description=description.strip() if isinstance(description, str) else "",
            )
        )
    return skills


def match_prompt_skill(
    query: str, skills: list[PromptSkill] | None = None
) -> tuple[PromptSkill, str, str] | None:
    """Return (skill, matched trigger, text after it) when the query starts with a trigger.

    The trigger must be followed by whitespace or the end of the query.
    """
    if skills is None:
        skills = load_prompt_skills()
    text = query.lstrip()
    candidates = [(trigger, skill) for skill in skills for trigger in skill.triggers]
    # Longest trigger first so "/en" does not shadow e.g. "/en us".
    for trigger, skill in sorted(candidates, key=lambda c: len(c[0]), reverse=True):
        if not text.startswith(trigger):
            continue
        rest = text[len(trigger):]
        if not rest or rest[0].isspace():
            return skill, trigger, rest.strip()
    return None


def prompt_skill_messages(skill: PromptSkill, trigger: str, text: str) -> list[dict]:
    user_content = f"{trigger} {text}" if skill.keeps_trigger else text
    return [
        {"role": "system", "content": skill.prompt},
        {"role": "user", "content": user_content},
    ]
