import unittest
from unittest.mock import MagicMock, patch

import coco
from tools.kyoko import agent as kyoko


class KyokoTests(unittest.TestCase):
    def test_registered(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]
        self.assertEqual(names.count("kyoko"), 1)
        self.assertIn("kyoko", coco.TOOL_HANDLERS)

    def test_knowledge_is_retrieved(self) -> None:
        documents = coco.load_local_knowledge()
        self.assertIn(
            "tools/kyoko/knowledge/kyoko.yaml",
            [doc["_source"] for doc in documents],
        )
        scored = coco.score_knowledge("real_map の component のタグを kyoko で調べて", documents)
        self.assertIn("tools/kyoko/knowledge/kyoko.yaml", [doc["_source"] for doc in scored])

    def test_rejects_write_and_multi_statement(self) -> None:
        for query in ("DELETE FROM t", "SELECT 1; DROP TABLE t", "", "update t set a=1"):
            with self.assertRaises(ValueError):
                kyoko.query_kyoko(query)

    def test_uses_realmap_credentials(self) -> None:
        cursor = MagicMock()
        cursor.fetchmany.return_value = [{"a": 1}]
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with (
            patch.dict(kyoko.os.environ, {"REALMAP_USER": "u", "REALMAP_PASSWORD": "p"}, clear=True),
            patch.object(kyoko.pymysql, "connect", return_value=connection) as connect,
        ):
            result = kyoko.query_kyoko("SELECT 1;")

        kwargs = connect.call_args.kwargs
        self.assertEqual((kwargs["host"], kwargs["port"]), ("192.168.10.7", 3306))
        self.assertEqual((kwargs["user"], kwargs["password"]), ("u", "p"))
        cursor.execute.assert_called_once_with("SELECT 1")
        self.assertEqual(result, {"rows": [{"a": 1}], "row_count": 1, "truncated": False})

    def test_sql_error_returns_query_and_schema_hint(self) -> None:
        cursor = MagicMock()
        cursor.execute.side_effect = kyoko.pymysql.err.OperationalError(
            1054, "Unknown column 'caption' in 'field list'"
        )
        connection = MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        with (
            patch.dict(kyoko.os.environ, {"REALMAP_USER": "u", "REALMAP_PASSWORD": "p"}, clear=True),
            patch.object(kyoko.pymysql, "connect", return_value=connection),
        ):
            result = kyoko.query_kyoko("SELECT caption FROM tag")

        self.assertIn("Unknown column", result["error"])
        self.assertEqual(result["query"], "SELECT caption FROM tag")
        self.assertIn("tag(id, value", result["hint"])
        connection.close.assert_called_once()

    def test_react_loop_lets_llm_retry_after_sql_error(self) -> None:
        def call(query: str, call_id: str) -> dict:
            return {
                "role": "assistant",
                "tool_calls": [{
                    "id": call_id,
                    "function": {"name": "kyoko", "arguments": f'{{"query": "{query}"}}'},
                }],
            }

        error = {"tool_name": "kyoko", "error": "Unknown column 'caption'", "hint": "schema"}
        rows = {"rows": [{"value": "online_service"}], "row_count": 1, "truncated": False}
        responses = [
            {"choices": [{"message": call("SELECT value FROM tag", "call-2")}]},
            {"choices": [{"message": {"role": "assistant", "content": "タグは online_service です"}}]},
        ]
        with (
            patch("coco.execute_tool", side_effect=[error, rows]) as execute_tool,
            patch("coco.call_llm", side_effect=responses),
        ):
            answer, results = coco.run_kyoko_react(
                [{"role": "user", "content": "タグを教えて"}],
                call("SELECT caption FROM tag", "call-1"),
            )

        self.assertEqual(answer, "タグは online_service です")
        self.assertEqual(results, [error, rows])
        self.assertEqual(execute_tool.call_args.args, ("kyoko", {"query": "SELECT value FROM tag"}))


if __name__ == "__main__":
    unittest.main()
