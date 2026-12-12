import subprocess

SHELL_TIMEOUT_SECONDS = 60
MAX_OUTPUT_CHARS = 20000


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... (truncated, {len(text)} chars)"


def run_shell(command: str):
    """Coco が動いている Linux (WSL) の bash でコマンドを実行する。"""
    try:
        result = subprocess.run(
            ["bash", "-c", command],
            capture_output=True,
            text=True,
            timeout=SHELL_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return {
            "error": f"Command timed out after {SHELL_TIMEOUT_SECONDS} seconds",
            "returncode": None,
        }

    response = {
        "stdout": _truncate(result.stdout),
        "stderr": _truncate(result.stderr),
        "returncode": result.returncode,
    }
    if result.returncode != 0:
        response["error"] = f"Command failed with exit code {result.returncode}"
    return response
