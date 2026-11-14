"""`replyline doctor --json` shape."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from replyline import cli
from replyline.setup import harness, service
from replyline.setup.runner import Result
from tests.setup_fakes import FakeRunner, home_fixture  # noqa: F401


def test_doctor_json_shape(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(service, "platform", lambda: "mac")
    sqlite3.connect(home / "t3.sqlite").execute("create table t (x)").connection.close()
    (home / "t3").write_text("")
    (home / ".claude").mkdir()
    harness.install("claude", Path("/r/bin/replyline"), FakeRunner())
    r = FakeRunner()
    r.respond(["launchctl", "print"], Result(0, "state = running"))
    r.http["http://127.0.0.1:5188/"] = 404
    code = cli.main(["doctor", "--json", "--quick"], r)
    report = json.loads(capsys.readouterr().out)
    assert set(report) == {"ok", "checks"}
    assert all(set(c) == {"name", "ok", "detail"} for c in report["checks"])
    by = {c["name"]: c["ok"] for c in report["checks"]}
    assert by["t3:db"] and by["service"] and by["server:port"] and by["hooks:claude"]
    assert by["hooks:codex"] is None  # no ~/.codex: not applicable
    assert by["server:publicUrl"] is False  # never set up
    assert report["ok"] is False and code == 1


def test_doctor_text(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["doctor", "--quick"], FakeRunner())
    out = capsys.readouterr().out
    assert "[BAD] t3:db" in out and "problems found" in out


def test_doctor_tts_and_key(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from replyline import secrets, tts

    class Eng:
        def warm(self) -> None:
            pass

    monkeypatch.setattr(tts, "engine", lambda cfg: Eng())
    seen: list[str] = []
    monkeypatch.setattr(
        secrets, "describe", lambda n: seen.append(n) or {"set": True, "store": "keychain", "masked": "sk-…abcd"}
    )
    cli.main(["config", "set", "tts.default", "gateway:Puck"], FakeRunner())
    cli.main(["doctor", "--json"], FakeRunner())
    by = {c["name"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    assert by["tts:engine"] == {"name": "tts:engine", "ok": True, "detail": "gateway:Puck"}
    assert seen == ["ai-gateway"]
    assert by["tts:key"] == {"name": "tts:key", "ok": True, "detail": "keychain sk-…abcd"}


def test_doctor_codex_needs_feature_flag(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (home / ".codex").mkdir()
    harness.install("codex", Path("/r/bin/replyline"), FakeRunner())
    cli.main(["doctor", "--json", "--quick"], FakeRunner())
    by = {c["name"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    assert by["hooks:codex"]["ok"] is False and "features" in by["hooks:codex"]["detail"]
    (home / ".codex" / "config.toml").write_text("[features]\nhooks = true\n")
    cli.main(["doctor", "--json", "--quick"], FakeRunner())
    by = {c["name"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    assert by["hooks:codex"]["ok"] is True
