"""Tests for confirming run_shell / run_powershell before running them (POST /confirm)."""

import json
import subprocess

import coco
from tools import powershell


def tool_call_message(name: str, arguments: dict, call_id: str = "call_1") -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }
                    ],
                }
            }
        ]
    }


def text_message(content: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def setup(monkeypatch, responses, executed):
    monkeypatch.setattr(coco, "retrieve_knowledge", lambda query: [])
    monkeypatch.setattr(coco, "load_learned_knowledge", lambda: [])
    calls = []

    def fake_llm(messages, tools=None):
        calls.append((messages, tools))
        return next(responses)

    monkeypatch.setattr(coco, "call_llm", fake_llm)
    monkeypatch.setattr(
        coco, "execute_tool", lambda name, args: executed.append((name, args)) or {"stdout": "ok\n", "returncode": 0}
    )
    return calls


def test_ask_does_not_run_shell_command_until_confirmed(monkeypatch):
    executed = []
    calls = setup(
        monkeypatch,
        iter([tool_call_message("run_shell", {"command": "ls -la /var/tmp"}), text_message("ok と出ました")]),
        executed,
    )

    result = coco.ask(coco.AskRequest(query="/var/tmp を ls -la して"))

    assert executed == []
    assert result["tool"] == "run_shell"
    assert result["confirmation"]["script"] == "ls -la /var/tmp"
    assert result["confirmation"]["running_message"] == "Linux (WSL) の bash で実行中..."
    assert "Linux (WSL) の bash" in result["confirmation"]["summary"]

    confirmed = coco.confirm(coco.ConfirmRequest(id=result["confirmation"]["id"], approved=True))

    assert executed == [("run_shell", {"command": "ls -la /var/tmp"})]
    assert confirmed["answer"] == "ok と出ました"
    assert confirmed["tool_result"]["approved_by_user"] is True
    # 確認後の LLM には実行結果を見せ、ツールは渡さない
    messages, tools = calls[-1]
    assert tools is None
    assert messages[-1]["role"] == "tool"
    assert "ok" in messages[-1]["content"]


def test_rejected_command_is_not_run(monkeypatch):
    executed = []
    setup(monkeypatch, iter([tool_call_message("run_powershell", {"command": "Get-ChildItem C:\\"})]), executed)

    result = coco.ask(coco.AskRequest(query="C ドライブの一覧"))
    assert "Windows の PowerShell" in result["confirmation"]["summary"]

    rejected = coco.confirm(coco.ConfirmRequest(id=result["confirmation"]["id"], approved=False))

    assert executed == []
    assert rejected["tool_result"]["executed"] is False
    assert "キャンセル" in rejected["answer"]


def test_command_can_be_confirmed_only_once(monkeypatch):
    executed = []
    setup(
        monkeypatch,
        iter([tool_call_message("run_shell", {"command": "echo hi"}), text_message("hi")]),
        executed,
    )

    result = coco.ask(coco.AskRequest(query="echo hi して"))
    change_id = result["confirmation"]["id"]
    coco.confirm(coco.ConfirmRequest(id=change_id, approved=True))
    again = coco.confirm(coco.ConfirmRequest(id=change_id, approved=True))

    assert executed == [("run_shell", {"command": "echo hi"})]
    assert again["tool_result"] == {"applied": False}


def test_empty_command_is_refused_without_confirmation(monkeypatch):
    executed = []
    setup(monkeypatch, iter([tool_call_message("run_shell", {"command": "  "})]), executed)

    result = coco.ask(coco.AskRequest(query="何か実行して"))

    assert executed == []
    assert "confirmation" not in result
    assert result["tool_result"]["error"] == "command is required"


def test_answer_falls_back_to_raw_output_when_llm_is_silent(monkeypatch):
    executed = []
    setup(
        monkeypatch,
        iter([tool_call_message("run_shell", {"command": "echo hi"}), text_message("")]),
        executed,
    )

    result = coco.ask(coco.AskRequest(query="echo hi して"))
    confirmed = coco.confirm(coco.ConfirmRequest(id=result["confirmation"]["id"], approved=True))

    assert confirmed["answer"].startswith("コマンドの実行結果:")
    assert "ok" in confirmed["answer"]


def test_run_powershell_times_out(monkeypatch):
    def fake_run(*args, **kwargs):
        assert kwargs["timeout"] == powershell.SHELL_TIMEOUT_SECONDS
        raise subprocess.TimeoutExpired(cmd="powershell.exe", timeout=kwargs["timeout"])

    monkeypatch.setattr(powershell.subprocess, "run", fake_run)

    result = powershell.run_powershell("Start-Sleep 100")

    assert result["returncode"] is None
    assert "timed out" in result["error"]
