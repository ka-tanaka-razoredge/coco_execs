"""kyoko: 192.168.10.7:3306 の MySQL に読み取り専用クエリを投げるツール。

認証は環境変数 REALMAP_USER / REALMAP_PASSWORD を使う。
REALMAP_DATABASE を設定すると既定のデータベースになる (任意)。
"""

import datetime
import decimal
import os
from pathlib import Path

import pymysql

KYOKO_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "knowledge"
KYOKO_HOST = "192.168.10.7"
KYOKO_PORT = 3306
KYOKO_ROW_LIMIT = 200
MAX_KYOKO_TOOL_STEPS = 3
_READ_ONLY_PREFIXES = ("select", "with", "show", "describe", "desc", "explain")

# LLM が列名を取り違えないよう、ツール説明とエラー時のヒントに使う
KYOKO_SCHEMA = (
    "component(id, caption, logo, what, supplement, uri, represent, serial_number, created_at, updated_at); "
    "atom(id, caption, logo, what, supplement, uri, represent, serial_number, created_at, updated_at, got_date); "
    "component_and_component(id, parent -> component.id, child -> component.id, `index`, crated_at, updated_at); "
    "component_and_thumbnail(id, component -> component.id, thumbnail, serial_number, created_at, updated_at); "
    "resource_and_tag(id, resource = 'component', tagged_id -> component.id, tag_id -> tag.id, serial_number); "
    "tag(id, value, create_at, updated_at). "
    "Only component and atom have caption; a tag's name is tag.value."
)


def _is_read_only_query(query: str) -> bool:
    normalized = query.strip().lower()
    if not normalized:
        return False
    # 複文 (末尾以外のセミコロン) は禁止
    if ";" in normalized.rstrip(";"):
        return False
    first_word = normalized.split(None, 1)[0]
    return first_word in _READ_ONLY_PREFIXES


def _to_json_value(value):
    if isinstance(value, (datetime.date, datetime.datetime, datetime.time)):
        return value.isoformat()
    if isinstance(value, datetime.timedelta):
        return str(value)
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def query_kyoko(query: str, database: str | None = None):
    if not _is_read_only_query(query):
        raise ValueError(
            "Only a single read-only query is allowed (SELECT / WITH / SHOW / DESCRIBE / EXPLAIN)."
        )

    user = os.environ.get("REALMAP_USER")
    password = os.environ.get("REALMAP_PASSWORD")
    if not user or not password:
        raise RuntimeError("REALMAP_USER, REALMAP_PASSWORD must be set")

    connection = pymysql.connect(
        host=KYOKO_HOST,
        port=KYOKO_PORT,
        user=user,
        password=password,
        database=database or os.environ.get("REALMAP_DATABASE") or None,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=10,
        read_timeout=60,
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute(query.strip().rstrip(";"))
            rows = cursor.fetchmany(KYOKO_ROW_LIMIT + 1)
    except pymysql.MySQLError as error:
        # LLM が SQL を直して再実行できるよう、実行した SQL とスキーマを返す
        return {
            "tool_name": "kyoko",
            "error": str(error),
            "error_type": error.__class__.__name__,
            "query": query,
            "hint": "Fix the SQL and call kyoko again. Schema: " + KYOKO_SCHEMA,
        }
    finally:
        connection.close()

    truncated = len(rows) > KYOKO_ROW_LIMIT
    rows = [
        {key: _to_json_value(value) for key, value in row.items()}
        for row in rows[:KYOKO_ROW_LIMIT]
    ]
    return {"rows": rows, "row_count": len(rows), "truncated": truncated}


KYOKO_TOOL_LIST = [
    {
        "type": "function",
        "function": {
            "name": "kyoko",
            "description": (
                "Query the real_map MySQL database at 192.168.10.7:3306. "
                "Only the real_map database is accessible; for razor_edge use query_razor_edge instead. "
                "The query argument must be a single read-only SQL statement starting with SELECT, WITH, SHOW, DESCRIBE or EXPLAIN. "
                "Never pass natural language. Use only these columns: " + KYOKO_SCHEMA
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Read-only SQL only. Example: SHOW TABLES",
                    },
                },
                "required": ["query"],
            },
        },
    },
]

# データベースは REALMAP_DATABASE に固定する (LLM に別 DB を指定させない)
KYOKO_TOOL_NAMES = {tool["function"]["name"] for tool in KYOKO_TOOL_LIST}

KYOKO_TOOL_HANDLERS = {
    "kyoko": lambda args: query_kyoko(args["query"]),
}
