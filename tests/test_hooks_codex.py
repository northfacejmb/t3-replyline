"""Codex adapter, driven with payloads shaped like the schemas embedded in codex-cli 0.167."""

from __future__ import annotations

import io
import json

import pytest

pytest.register_assert_rewrite("tests.hooks_support")

from tests.hooks_support import THREAD, add_message, add_native, write_config

pytest_plugins = ["tests.hooks_support"]

from replyline import hooks
from replyline.hooks import codex

PROMPT = "summarise the open PRs"
SESSION = "01a14327-79cc-7231-8c6a-62c6ef8f8fe9"


def user_prompt_submit(prompt: str = PROMPT) -> dict:
    return {
        "hook_event_name": "UserPromptSubmit",
        "session_id": SESSION,
        "turn_id": "turn-1",
        "cwd": "/work",
        "model": "gpt-6-luna",
        "permission_mode": "default",
        "transcript_path": None,
        "prompt": prompt,
    }


def stop() -> dict:
    return {
        "hook_event_name": "Stop",
        "session_id": SESSION,
        "turn_id": "turn-1",
        "cwd": "/work",
        "model": "gpt-6-luna",
        "permission_mode": "default",
        "transcript_path": None,
        "stop_hook_active": False,
        "last_assistant_message": "done",
    }


def run_hook(monkeypatch, capsys, mode: str, event: dict) -> str:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
    hooks.run("codex", mode)
    return capsys.readouterr().out


def test_prompt_output_matches_codex_schema(hook_db, server, tmp_path, monkeypatch, capsys):
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    out = json.loads(run_hook(monkeypatch, capsys, "prompt", user_prompt_submit()))
    assert set(out) == {"hookSpecificOutput"}
    assert set(out["hookSpecificOutput"]) == {"hookEventName", "additionalContext"}  # schema: no other keys
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "mcp__t3-code__html_render" in out["hookSpecificOutput"]["additionalContext"]


def test_thread_from_env_when_present(hook_db, monkeypatch):
    monkeypatch.setenv("T3CODE_THREAD_ID", "t-env")
    assert codex.thread_id(user_prompt_submit()) == "t-env"


def test_thread_from_session_id_when_env_missing(hook_db, monkeypatch):
    monkeypatch.delenv("T3CODE_THREAD_ID")
    add_native(hook_db, SESSION, THREAD)
    assert codex.thread_id(user_prompt_submit()) == THREAD


def test_session_id_lookup_is_exact(hook_db, monkeypatch):
    monkeypatch.delenv("T3CODE_THREAD_ID")
    add_native(hook_db, SESSION + "-other", "mcp:other")
    assert codex.thread_id(user_prompt_submit()) == ""
    assert codex.thread_id({"hook_event_name": "Stop"}) == ""


def test_full_flow_without_env_via_session_id(hook_db, server, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("T3CODE_THREAD_ID")
    add_native(hook_db, SESSION, THREAD)
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    assert run_hook(monkeypatch, capsys, "prompt", user_prompt_submit())
    assert "turn=m1" in server.requests[0][0]


def test_stop_event_prepares_and_prints_nothing(hook_db, server, tmp_path, monkeypatch, capsys):
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    assert run_hook(monkeypatch, capsys, "stop", stop()) == ""
    assert len(server.requests) == 1


def test_codex_session_not_in_t3_is_silent(hook_db, server, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("T3CODE_THREAD_ID")  # a Codex CLI run outside T3
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    assert run_hook(monkeypatch, capsys, "prompt", user_prompt_submit()) == ""
    assert not server.requests


@pytest.mark.parametrize("bad", ["", "{"])
def test_bad_stdin_is_silent(hook_db, monkeypatch, capsys, bad):
    monkeypatch.setattr("sys.stdin", io.StringIO(bad))
    hooks.run("codex", "prompt")
    assert capsys.readouterr().out == ""
