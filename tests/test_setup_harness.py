"""Hook JSON edits: idempotent, backed up, other hooks untouched."""

from __future__ import annotations

import json
from pathlib import Path

from replyline.setup import harness
from tests.setup_fakes import FakeRunner, home_fixture  # noqa: F401

BIN = Path("/opt/rl/.venv/bin/replyline")
OTHER = {"hooks": [{"type": "command", "command": "/x/other-hook stop", "timeout": 5}]}


def settings(home: Path, data: dict) -> Path:
    f = home / ".claude" / "settings.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data))
    return f


def backups(f: Path) -> list[Path]:
    return sorted(f.parent.glob(f"{f.name}.bak-replyline-*"))


def test_install_into_missing_file_adds_both_events(home: Path) -> None:
    assert harness.install("claude", BIN, FakeRunner())
    data = json.loads((home / ".claude" / "settings.json").read_text())
    assert data["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"] == f"{BIN} hook claude prompt"
    assert data["hooks"]["Stop"][0]["hooks"][0]["command"] == f"{BIN} hook claude stop"
    assert harness.installed(data) == {"UserPromptSubmit": True, "Stop": True}


def test_install_preserves_other_hooks_and_backs_up(home: Path) -> None:
    f = settings(home, {"model": "opus", "hooks": {"Stop": [OTHER], "PreToolUse": [OTHER]}})
    original = f.read_text()
    assert harness.install("claude", BIN, FakeRunner())
    data = json.loads(f.read_text())
    assert data["model"] == "opus"
    assert data["hooks"]["Stop"][0] == OTHER
    assert data["hooks"]["PreToolUse"] == [OTHER]
    assert len(data["hooks"]["Stop"]) == 2
    (b,) = backups(f)
    assert b.read_text() == original


def test_install_twice_is_a_no_op(home: Path) -> None:
    f = settings(home, {"hooks": {"Stop": [OTHER]}})
    assert harness.install("claude", BIN, FakeRunner())
    after_first = f.read_text()
    assert not harness.install("claude", BIN, FakeRunner())
    assert f.read_text() == after_first
    assert len(backups(f)) == 1


def test_install_keeps_position_when_others_added_after(home: Path) -> None:
    f = settings(home, {})
    harness.install("claude", BIN, FakeRunner())
    data = json.loads(f.read_text())
    data["hooks"]["Stop"].append(OTHER)
    f.write_text(json.dumps(data))
    assert not harness.install("claude", BIN, FakeRunner())


def test_install_replaces_stale_entry(home: Path) -> None:
    old = {"hooks": [{"type": "command", "command": "/old/bin/replyline hook claude stop", "timeout": 5}]}
    f = settings(home, {"hooks": {"Stop": [old, old]}})
    harness.install("claude", BIN, FakeRunner())
    cmds = [h["command"] for g in json.loads(f.read_text())["hooks"]["Stop"] for h in g["hooks"]]
    assert cmds == [f"{BIN} hook claude stop"]


def test_uninstall_removes_only_ours(home: Path) -> None:
    mixed = {
        "matcher": "",
        "hooks": [OTHER["hooks"][0], {"type": "command", "command": "rl/replyline hook claude stop"}],
    }
    f = settings(home, {"hooks": {"Stop": [mixed], "PreToolUse": [OTHER]}})
    harness.install("claude", BIN, FakeRunner())
    assert harness.uninstall("claude", FakeRunner())
    data = json.loads(f.read_text())
    assert data["hooks"]["Stop"] == [{"matcher": "", "hooks": [OTHER["hooks"][0]]}]
    assert "UserPromptSubmit" not in data["hooks"]
    assert data["hooks"]["PreToolUse"] == [OTHER]
    assert len(backups(f)) == 2
    assert not harness.uninstall("claude", FakeRunner())


def test_codex_file_and_quoted_bin(home: Path) -> None:
    bin_path = Path("/Users/me/My Apps/.venv/bin/replyline")
    harness.install("codex", bin_path, FakeRunner())
    data = json.loads((home / ".codex" / "hooks.json").read_text())
    assert data["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"] == (
        "'/Users/me/My Apps/.venv/bin/replyline' hook codex prompt"
    )


def test_dry_run_writes_nothing(home: Path) -> None:
    f = settings(home, {"hooks": {}})
    r = FakeRunner(dry_run=True)
    assert harness.install("claude", BIN, r)
    assert json.loads(f.read_text()) == {"hooks": {}}
    assert not backups(f)
    assert "would write" in r.out
