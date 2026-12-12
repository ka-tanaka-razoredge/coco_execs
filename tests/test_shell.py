import subprocess
import unittest
from unittest.mock import patch

import coco
from tools import shell
from tools.shell import run_shell


class RunShellTests(unittest.TestCase):
    def test_runs_linux_command(self) -> None:
        result = run_shell("ls -la /")

        self.assertEqual(result["returncode"], 0)
        self.assertIn("total", result["stdout"])
        self.assertNotIn("error", result)

    def test_reports_failure_as_error(self) -> None:
        result = run_shell("ls -la /no/such/dir")

        self.assertNotEqual(result["returncode"], 0)
        self.assertIn("error", result)
        self.assertIn("No such file", result["stderr"])

    def test_timeout_returns_error(self) -> None:
        with patch.object(
            shell.subprocess, "run", side_effect=subprocess.TimeoutExpired("bash", 60)
        ):
            result = run_shell("sleep 100")

        self.assertIn("timed out", result["error"])

    def test_long_output_is_truncated(self) -> None:
        result = run_shell(f"head -c {shell.MAX_OUTPUT_CHARS + 100} /dev/zero | tr '\\0' a")

        self.assertIn("truncated", result["stdout"])


class RunShellRegistrationTests(unittest.TestCase):
    def test_registered_as_tool(self) -> None:
        names = [tool["function"]["name"] for tool in coco.LLM_TOOL_LIST]

        self.assertEqual(names.count("run_shell"), 1)
        self.assertIn("run_shell", coco.TOOL_HANDLERS)

    def test_execute_tool_dispatches_to_shell(self) -> None:
        result = coco.execute_tool("run_shell", {"command": "echo hello"})

        self.assertEqual(result["stdout"], "hello\n")


if __name__ == "__main__":
    unittest.main()
