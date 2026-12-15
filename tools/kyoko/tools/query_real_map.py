"""query_real_map: 192.168.10.7:3306 の MySQL (real_map) に読み取り専用クエリを投げる Kyoko のツール。

認証は環境変数 REALMAP_USER / REALMAP_PASSWORD を使う。
REALMAP_DATABASE を設定すると既定のデータベースになる (任意)。
"""

import datetime
import decimal
import os

import pymysql

REAL_MAP_HOST = "192.168.10.7"
REAL_MAP_PORT = 3306
REAL_MAP_ROW_LIMIT = 200
_READ_ONLY_PREFIXES = ("select", "with", "show", "describe", "desc", "explain")

# LLM が列名を取り違えないよう、ツール説明とエラー時のヒントに使う
REAL_MAP_SCHEMA = (
    "component(id, caption, logo, what, supplement, uri, represent, serial_number, created_at, updated_at); "
    "atom(id, caption, logo, what, supplement, uri, represent, serial_number, created_at, updated_at, got_date); "
    "component_and_component(id, parent -> component.id, child -> component.id, `index`, crated_at, updated_at); "
    "component_and_thumbnail(id, component -> component.id, thumbnail, serial_number, created_at, updated_at); "
    "resource_and_tag(id, resource = 'component', tagged_id -> component.id, tag_id -> tag.id, serial_number); "
    "tag(id, value, create_at, updated_at). "
    "Only component and atom have caption; a tag's name is tag.value."
)


class RealMapConnectionError(Exception):
    """LLM に再試行させても直らないエラー (接続設定がない・接続できない)。Kyoko はこの文をそのまま答えにする。"""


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


def query_real_map(query: str, database: str | None = None):
    """SQL を 1 文実行して行を返す。

    - query が空・読み取り専用でない SQL: ValueError (LLM に直させる)
    - 認証の環境変数がない・接続できない: RealMapConnectionError (直らないので、そのまま答えにする)
    - SQL の誤り: 例外にせず、エラーとスキーマのヒントを dict で返す (LLM に直させる)
    """
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query is required")
    if not _is_read_only_query(query):
        raise ValueError(
            "Only a single read-only query is allowed (SELECT / WITH / SHOW / DESCRIBE / EXPLAIN)."
        )

    user = os.environ.get("REALMAP_USER")
    password = os.environ.get("REALMAP_PASSWORD")
    if not user or not password:
        raise RealMapConnectionError(
            "Database real_map の接続設定がありません (REALMAP_USER, REALMAP_PASSWORD must be set)。"
        )

    try:
        connection = pymysql.connect(
            host=REAL_MAP_HOST,
            port=REAL_MAP_PORT,
            user=user,
            password=password,
            database=database or os.environ.get("REALMAP_DATABASE") or None,
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=10,
            read_timeout=60,
        )
    except pymysql.MySQLError as error:
        raise RealMapConnectionError(f"Database real_map に接続できませんでした ({error})。") from error
    try:
        with connection.cursor() as cursor:
            cursor.execute(query.strip().rstrip(";"))
            rows = cursor.fetchmany(REAL_MAP_ROW_LIMIT + 1)
    except pymysql.MySQLError as error:
        # LLM が SQL を直して再実行できるよう、実行した SQL とスキーマを返す
        return {
            "tool_name": "query_real_map",
            "error": str(error),
            "error_type": error.__class__.__name__,
            "query": query,
            "hint": "Fix the SQL and call query_real_map again. Schema: " + REAL_MAP_SCHEMA,
        }
    finally:
        connection.close()

    truncated = len(rows) > REAL_MAP_ROW_LIMIT
    rows = [
        {key: _to_json_value(value) for key, value in row.items()}
        for row in rows[:REAL_MAP_ROW_LIMIT]
    ]
    return {"rows": rows, "row_count": len(rows), "truncated": truncated}


def handle_query_real_map(args: dict):
    """LLM の tool_calls の引数で query_real_map を呼ぶ。データベースは REALMAP_DATABASE に固定する。"""
    return query_real_map(args.get("query"))


# データベースは REALMAP_DATABASE に固定する (LLM に別 DB を指定させない)
QUERY_REAL_MAP_TOOL_SPEC = {
    "type": "function",
    "function": {
        "name": "query_real_map",
        "description": (
            "Query the real_map MySQL database at 192.168.10.7:3306. "
            "The query argument must be a single read-only SQL statement starting with SELECT, WITH, SHOW, DESCRIBE or EXPLAIN. "
            "Never pass natural language. Use only these columns: " + REAL_MAP_SCHEMA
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
}
