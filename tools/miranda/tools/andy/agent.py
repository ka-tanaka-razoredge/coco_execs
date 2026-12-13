"""Andy: Database razoredge の担当。自然言語の質問を read-only SQL にして実行し、結果から答える。

流れ: configurations/ANDY.md とテーブル・カラムの意味 (configurations/knowledge/) を読み、テーブル定義を取る (information_schema、プロセス内で1回だけ) → LLM が SQL を書く
→ query_razor_edge で実行 (失敗したらエラーを LLM に見せて1回だけ書き直させる) → LLM が結果から答える。
SQL の実行と read-only の確認は query_razor_edge に任せる。
"""

import json
import logging
import os
from pathlib import Path

import requests

from llm_masking import Masker

from .tools.query_razor_edge import query_razor_edge


logger = logging.getLogger(__name__)

CONFIGURATIONS_DIR = Path(__file__).resolve().parent / "configurations"
CONFIGURATION_FILE = CONFIGURATIONS_DIR / "ANDY.md"
# テーブルやカラムの意味 (LLM は razoredge を知らないので、人が書いて渡す)
KNOWLEDGE_DIR = CONFIGURATIONS_DIR / "knowledge"
# Zone.Identifier などの付属ファイルを読まないよう、拡張子で絞る
KNOWLEDGE_SUFFIXES = {".md", ".yaml", ".yml"}

DEFAULT_LOCALAI_URL = "http://localhost:8823/v1/chat/completions"
DEFAULT_MODEL = "llama31"
DEFAULT_MAX_TOKENS = 1000
REQUEST_TIMEOUT_SECONDS = 120
# LLM に見せる結果の上限 (文字数)。テーブル定義には上限を設けない (1 テーブル 1 行で約 1,000 字)
RESULT_CHAR_LIMIT = 6000

TABLES = ("sailing_ships", "bottles", "sports", "hands", "matrices", "bumps", "soms")
SCHEMA_QUERY = (
    "SELECT table_name, column_name, data_type FROM information_schema.columns "
    "WHERE table_schema = DATABASE() AND table_name IN ("
    + ", ".join(f"'{table}'" for table in TABLES)
    + ") ORDER BY table_name, ordinal_position"
)

TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "andy",
        "description": (
            "Ask Andy, the agent in charge of the razoredge database, a question in natural "
            "language. Andy writes read-only SQL, runs it, and answers from the returned rows. "
            "Pass the user's question as-is; do not write SQL yourself."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The user's question about the razoredge database, as-is.",
                }
            },
            "required": ["question"],
        },
    },
}

_schema_cache: str | None = None


# ---------- プロンプト ----------

def _load_configuration() -> str:
    try:
        return CONFIGURATION_FILE.read_text(encoding="utf-8").strip()
    except OSError as error:
        logger.warning("Skipping unreadable Andy configuration %s: %s", CONFIGURATION_FILE, error)
        return ""


def load_knowledge() -> str:
    """knowledge/ のファイルを、ファイル名の順につなげて返す。"""
    if not KNOWLEDGE_DIR.is_dir():
        return ""
    sections = []
    for path in sorted(KNOWLEDGE_DIR.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in KNOWLEDGE_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError as error:
            logger.warning("Skipping unreadable Andy knowledge %s: %s", path, error)
            continue
        if text:
            sections.append(f"<!-- {path.relative_to(CONFIGURATIONS_DIR).as_posix()} -->\n{text}")
    return "\n\n".join(sections)


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "..."


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _schema_rows(result) -> list[dict]:
    """query_razor_edge の結果から、TABLE_NAME / COLUMN_NAME / DATA_TYPE を持つ dict を取り出す。

    gold の API は {"results": [{"columns": {...}}]} のように、行をテーブル名で包んで返す。
    """
    rows = []

    def visit(value) -> None:
        if isinstance(value, dict):
            keys = {key.lower(): key for key in value}
            if "table_name" in keys and "column_name" in keys:
                rows.append(
                    {
                        "table": str(value[keys["table_name"]]),
                        "column": str(value[keys["column_name"]]),
                        "type": str(value.get(keys.get("data_type", ""), "")),
                    }
                )
                return
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(result)
    return rows


def format_schema(result) -> str:
    """テーブル定義を 1 テーブル 1 行 (`table: column type, ...`) にする。形がわからなければ JSON のまま。"""
    rows = _schema_rows(result)
    if not rows:
        return _dump(result)
    tables: dict[str, list[str]] = {}
    for row in rows:
        tables.setdefault(row["table"], []).append(f"{row['column']} {row['type']}".strip())
    return "\n".join(f"{table}: {', '.join(columns)}" for table, columns in tables.items())


def get_schema() -> str:
    """テーブル定義を information_schema から取る。取れなければ空文字 (テーブル名だけで進める)。"""
    global _schema_cache
    if _schema_cache is None:
        try:
            _schema_cache = format_schema(query_razor_edge(SCHEMA_QUERY))
        except Exception as error:  # noqa: BLE001 - 定義が取れなくても質問には進む
            logger.warning("Andy could not read the razoredge schema: %s", error)
            return ""
    return _schema_cache


def build_system_prompt() -> str:
    prompt = _load_configuration()
    knowledge = load_knowledge()
    if knowledge:
        prompt += f"\n\n## テーブルとカラムの意味\n{knowledge}"
    schema = get_schema()
    if schema:
        prompt += f"\n\n## カラム (テーブル: カラム 型, ...)\n{schema}"
    return prompt


# ---------- LocalAI の呼び出し ----------

def call_llm(messages: list[dict], json_mode: bool = False) -> str:
    """messages を送り、アシスタントの応答本文を返す。失敗したら RuntimeError。"""
    url = os.environ.get("LOCALAI_URL") or DEFAULT_LOCALAI_URL
    # 名前などの値はプレースホルダにして送り、応答で戻す (SQL に書き写させると化けるため)
    masker = Masker(messages)
    payload = {
        "model": os.environ.get("ANDY_MODEL") or DEFAULT_MODEL,
        "messages": masker.mask_messages(messages),
        "temperature": 0.1,
        "max_tokens": int(os.environ.get("ANDY_MAX_TOKENS") or DEFAULT_MAX_TOKENS),
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    try:
        response = requests.post(url, json=payload, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
        return masker.unmask_text(response.json()["choices"][0]["message"]["content"] or "")
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Andy LLM request failed: {error}") from error


def _parse_query(content: str) -> str:
    """LLM の出力 {"query": "..."} から SQL を取り出す。"""
    try:
        query = json.loads(content).get("query")
    except (ValueError, AttributeError) as error:
        raise ValueError(f"output is not a JSON object: {error}") from error
    if not isinstance(query, str) or not query.strip():
        raise ValueError('output has no "query" string')
    return query.strip()


# ---------- やり取り ----------

def _write_and_run_query(messages: list[dict]) -> tuple[str, object]:
    """SQL を書かせて実行する。失敗したらエラーを見せて1回だけ書き直させる。"""
    content = call_llm(messages, json_mode=True)
    try:
        query = _parse_query(content)
        return query, query_razor_edge(query)
    except (ValueError, requests.RequestException) as error:
        logger.info("Andy query failed, retrying once: %s", error)
        messages += [
            {"role": "assistant", "content": content},
            {
                "role": "user",
                "content": (
                    f"前回の SQL は失敗しました({error})。直した SQL を、説明を付けず "
                    '{"query": "..."} の形の JSON オブジェクトだけで返してください。'
                ),
            },
        ]
        query = _parse_query(call_llm(messages, json_mode=True))
        return query, query_razor_edge(query)


def _answer(system_prompt: str, question: str, query: str, rows) -> str:
    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                f"質問: {question}\n\n実行した SQL: {query}\n\n"
                f"結果:\n{_truncate(_dump(rows), RESULT_CHAR_LIMIT)}\n\n"
                "この結果だけを根拠に、質問に答えてください。"
            ),
        },
    ]
    return call_llm(messages).strip()


# ---------- 公開関数 ----------

def andy(question: str) -> dict:
    """razoredge についての質問に答える。答え・実行した SQL・取ってきた行 (query_razor_edge の結果そのまま) を返す。

    答えは Andy が行から書いた要約で、行の中身をすべて含むとは限らないので、行も別に返す。
    LLM に渡るときは Coco の compact_tool_result_for_prompt が切り詰める。
    """
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question is required")
    question = question.strip()

    system_prompt = build_system_prompt()
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": question},
    ]
    query, rows = _write_and_run_query(messages)
    return {"answer": _answer(system_prompt, question, query, rows), "query": query, "rows": rows}
