import subprocess

from tools.shell import SHELL_TIMEOUT_SECONDS


def run_powershell(command: str):
    try:
        result = subprocess.run(
            ["powershell.exe", "-Command", command],
            capture_output=True,
            text=True,
            timeout=SHELL_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return {
            "error": f"Command timed out after {SHELL_TIMEOUT_SECONDS} seconds",
            "returncode": None,
        }

    return {
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode
    }
