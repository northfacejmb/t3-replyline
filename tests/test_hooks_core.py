from __future__ import annotations

import io
import json
import threading
import time

import pytest

pytest.register_assert_rewrite("tests.hooks_support")

from tests.hooks_support import PUBLIC, THREAD, add_message, free_port, write_config

pytest_plugins = ["tests.hooks_support"]

from replyline import hooks, security
from replyline.hooks import claude, core

PROMPT = "please fix the login bug"


def run_hook(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], harness: str, mode: str, event: dict):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
    hooks.run(harness, mode)
    return capsys.readouterr().out


def test_prompt_event_emits_html_render_instruction(hook_db, server, tmp_path, monkeypatch, capsys):
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    out = run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT})
    ctx = json.loads(out)["hookSpecificOutput"]
    assert ctx["hookEventName"] == "UserPromptSubmit"
    assert "mcp__t3-code__html_render" in ctx["additionalContext"]
    assert f'<iframe src="{PUBLIC}/abc123XYZ0"></iframe><style>{core.CSS}</style>' in ctx["additionalContext"]
    path, headers = server.requests[0]
    assert path == f"/prepare?thread={THREAD.replace(':', '%3A')}&turn=m1"
    assert headers[security.TOKEN_HEADER] == security.local_token()


def test_stop_event_prepares_but_prints_nothing(hook_db, server, tmp_path, monkeypatch, capsys):
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    assert run_hook(monkeypatch, capsys, "claude", "stop", {}) == ""
    assert len(server.requests) == 1


def test_prompt_match_uses_first_200_chars_and_newest_typed_prompt(hook_db, server, tmp_path, monkeypatch, capsys):
    long_text = "x" * 300
    add_message(hook_db, "m1", "older prompt")
    add_message(hook_db, "m2", long_text)
    add_message(hook_db, "m3", "sent by an agent through the CLI", by="agent")  # not a typed prompt
    write_config(tmp_path, server.port)
    event = {"prompt": long_text[:250] + " plus an attachment note"}
    assert run_hook(monkeypatch, capsys, "claude", "prompt", event)
    assert "turn=m2" in server.requests[0][0]


@pytest.mark.parametrize(
    "on,source,silent", [(["phone"], "web", True), (["desktop"], "web", False), (["phone"], "mobile", False)]
)
def test_show_on_filters_by_creation_source(hook_db, server, tmp_path, monkeypatch, capsys, on, source, silent):
    add_message(hook_db, "m1", PROMPT, source=source)
    write_config(tmp_path, server.port, show={"on": on})
    out = run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT})
    assert (out == "") is silent
    assert bool(server.requests) is not silent


def test_silent_without_thread(hook_db, server, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("T3CODE_THREAD_ID")
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    assert run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT}) == ""
    assert not server.requests


def test_silent_when_server_down(hook_db, tmp_path, monkeypatch, capsys):
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, free_port())
    assert run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT}) == ""


def test_silent_without_public_url(hook_db, server, tmp_path, monkeypatch, capsys):
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    cfg = json.loads((tmp_path / "config" / "config.json").read_text())
    cfg["server"]["publicUrl"] = ""
    (tmp_path / "config" / "config.json").write_text(json.dumps(cfg))
    assert run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT}) == ""


@pytest.mark.parametrize("stdin", ["", "not json", "[1, 2]"])
def test_silent_on_bad_stdin(hook_db, server, tmp_path, monkeypatch, capsys, stdin):
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    hooks.run("claude", "prompt")
    assert capsys.readouterr().out == ""


def test_silent_when_db_missing(hook_db, server, tmp_path, monkeypatch, capsys):
    write_config(tmp_path, server.port)
    monkeypatch.setenv("REPLYLINE_T3_DB", str(tmp_path / "nope.sqlite"))
    assert run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT}) == ""


def test_unmatched_prompt_gives_up_after_the_wait(hook_db, server, tmp_path, monkeypatch, capsys):
    add_message(hook_db, "m1", "something else entirely")
    write_config(tmp_path, server.port)
    monkeypatch.setattr(core, "MATCH_WAIT", 0.3)
    t0 = time.monotonic()
    assert run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT}) == ""
    assert 0.3 <= time.monotonic() - t0 < 1.0
    assert not server.requests


def test_prompt_arriving_late_is_matched(hook_db, server, tmp_path, monkeypatch, capsys):
    write_config(tmp_path, server.port)
    threading.Timer(0.25, add_message, (hook_db, "m1", PROMPT)).start()
    t0 = time.monotonic()
    assert run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT})
    assert 0.2 <= time.monotonic() - t0 < core.MATCH_WAIT


def test_default_wait_is_one_and_a_half_seconds() -> None:
    assert core.MATCH_WAIT == 1.5


def test_hook_does_not_wait_when_prompt_is_already_there(hook_db, server, tmp_path, monkeypatch, capsys):
    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, server.port)
    t0 = time.monotonic()
    run_hook(monkeypatch, capsys, "claude", "prompt", {"prompt": PROMPT})
    assert time.monotonic() - t0 < 0.5


def test_unknown_harness_exits() -> None:
    with pytest.raises(SystemExit):
        hooks.run("emacs", "prompt")


def test_claude_adapter_shape(monkeypatch):
    monkeypatch.setenv("T3CODE_THREAD_ID", "t-9")
    assert claude.thread_id({}) == "t-9"
    assert claude.context_output("hi") == {
        "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "hi"}
    }


def test_cli_hook_is_silent_and_exits_zero_without_server(hook_db, tmp_path):
    import subprocess
    import sys

    add_message(hook_db, "m1", PROMPT)
    write_config(tmp_path, free_port())
    r = subprocess.run(
        [sys.executable, "-m", "replyline.cli", "hook", "claude", "prompt"],
        input=json.dumps({"prompt": PROMPT}),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert (r.returncode, r.stdout) == (0, "")
