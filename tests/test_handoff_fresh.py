from __future__ import annotations

import stat
from pathlib import Path

import pytest

from replyline.widgets import handoff

HELP_PLAIN = "FLAGS\n  --wait    Wait.\n  --json    JSON.\n"
HELP_FRESH = "FLAGS\n  --wait    Wait.\n  --fresh-context    New provider session.\n  --json    JSON.\n"
THREAD = {
    "title": "Fix login",
    "projectId": "p1",
    "worktreePath": "/w",
    "modelSelection": {"instanceId": "codex", "model": "m"},
}


def fake_t3(tmp_path: Path, help_text: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A `t3` stand-in: `thread send --help` prints help_text; every call is appended to calls.log."""
    log = tmp_path / "calls.log"
    script = tmp_path / "t3"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> {log}\n'
        f'if [ "$3" = "--help" ]; then printf %s {help_text!r}; exit 0; fi\n'
        f'if [ "$2" = "send" ]; then cat > {tmp_path}/stdin.txt; fi\n'
        'echo \'{"threadId":"new-1"}\'\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("T3CODE_CLI_PATH", str(script))
    handoff._flag_cache.clear()
    return log


def stub_exchange(monkeypatch: pytest.MonkeyPatch, provider: str = "codex") -> None:
    t = {**THREAD, "modelSelection": {"instanceId": provider, "model": "m"}}
    monkeypatch.setattr(handoff.t3db, "exchange", lambda thread, turn: (t, "asked", "replied"))


def test_flag_detected_and_cached(tmp_path, monkeypatch):
    log = fake_t3(tmp_path, HELP_FRESH, monkeypatch)
    assert handoff.fresh_context_flag() == "--fresh-context"
    assert handoff.fresh_context_flag() == "--fresh-context"
    assert log.read_text().count("--help") == 1


def test_no_flag_on_current_t3_help(tmp_path, monkeypatch):
    log = fake_t3(tmp_path, HELP_PLAIN, monkeypatch)
    assert handoff.fresh_context_flag() is None
    assert handoff.fresh_context_flag() is None
    assert log.read_text().count("--help") == 1  # absence is cached too


def test_missing_cli_is_none_and_not_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("T3CODE_CLI_PATH", str(tmp_path / "missing"))
    handoff._flag_cache.clear()
    assert handoff.fresh_context_flag() is None
    assert handoff._flag_cache == {}


@pytest.mark.parametrize("provider", ["codex", "claudeAgent", "opencode"])
def test_flag_present_sends_to_same_thread_for_every_provider(tmp_path, monkeypatch, provider):
    log = fake_t3(tmp_path, HELP_FRESH, monkeypatch)
    stub_exchange(monkeypatch, provider)
    r = handoff.start_handoff("th-1", "turn-1")
    assert r == {"ok": True, "same": True, "fresh": True}
    sends = [c for c in log.read_text().splitlines() if "--help" not in c]
    assert sends == ["thread send --fresh-context th-1 -"]  # no /clear, no new thread
    assert "I cleared this session" in (tmp_path / "stdin.txt").read_text()
    assert "th-1" in (tmp_path / "stdin.txt").read_text()


def test_flag_absent_codex_starts_new_thread(tmp_path, monkeypatch):
    log = fake_t3(tmp_path, HELP_PLAIN, monkeypatch)
    stub_exchange(monkeypatch, "codex")
    r = handoff.start_handoff("th-1", "turn-1")
    assert r["ok"] and r["threadId"] == "new-1"
    assert any(c.startswith("thread start") for c in log.read_text().splitlines())


def test_flag_absent_claude_keeps_literal_clear(tmp_path, monkeypatch):
    log = fake_t3(tmp_path, HELP_PLAIN, monkeypatch)
    stub_exchange(monkeypatch, "claudeAgent")
    assert handoff.start_handoff("th-1", "turn-1") == {"ok": True, "same": True}
    handoff_calls = []
    for _ in range(100):  # the two sends run on a background thread
        handoff_calls = [c for c in log.read_text().splitlines() if "--help" not in c]
        if len(handoff_calls) == 2:
            break
        __import__("time").sleep(0.05)
    assert handoff_calls == ["thread send --wait th-1 /clear", "thread send th-1 -"]


def test_compose_text_fits_each_path():
    cold = handoff.compose("th-1", THREAD, "asked", "replied")  # codex, no flag: new thread
    assert not cold["same"] and cold["text"].startswith('Continue the work from T3 thread th-1 ("Fix login")')
    fresh = handoff.compose("th-1", THREAD, "asked", "replied", fresh=True)  # codex, flag: same thread
    assert fresh["same"] and fresh["fresh"] and fresh["text"].startswith("I cleared this session")
    assert "Continue the work from T3 thread" not in fresh["text"]
    claude = handoff.compose("th-1", {**THREAD, "modelSelection": {"instanceId": "claudeAgent"}}, "a", "b")
    assert (
        claude["same"]
        and not claude["fresh"]
        and claude["text"] == fresh["text"].replace("asked", "a").replace("replied", "b")
    )


def test_preview_follows_detection(tmp_path, monkeypatch):
    fake_t3(tmp_path, HELP_FRESH, monkeypatch)
    stub_exchange(monkeypatch, "codex")
    assert handoff.handoff("th-1", "turn-1")["same"] is True
    fake_t3(tmp_path, HELP_PLAIN, monkeypatch)
    assert handoff.handoff("th-1", "turn-1")["same"] is False


def test_failed_send_reports_error(tmp_path, monkeypatch):
    fake_t3(tmp_path, HELP_FRESH, monkeypatch)
    Path(tmp_path / "t3").write_text(
        '#!/bin/sh\nif [ "$3" = "--help" ]; then printf %s \'--fresh-context\'; exit 0; fi\necho boom >&2; exit 1\n'
    )
    stub_exchange(monkeypatch)
    assert handoff.start_handoff("th-1", "turn-1") == {"error": "boom"}
