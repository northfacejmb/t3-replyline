"""`replyline setup` / `uninstall`: flags, no-TTY behavior, dry run."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from setup_fakes import FakeRunner, home_fixture, kokoro_files  # noqa: F401

from replyline import cli
from replyline.setup import service, tailscale, wizard
from replyline.setup.runner import Result

BIN = "/r/.venv/bin/replyline"


@pytest.fixture(autouse=True)
def mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "platform", lambda: "mac")


def full_flags(home: Path) -> list[str]:
    m, v = kokoro_files(home)
    return ["setup", "--yes", "--kokoro-model", str(m), "--kokoro-voices", str(v), "--bin", BIN]


def cfg(home: Path) -> dict:
    return json.loads((home / ".config" / "replyline" / "config.json").read_text())


def test_parser_flags() -> None:
    a = cli.build_parser().parse_args(["setup", "--no-tailscale", "--claude", "--no-codex", "--speed", "1.2"])
    assert (a.tailscale, a.claude, a.codex, a.speed, a.service) == (False, True, False, 1.2, None)


def test_full_non_interactive_setup(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (home / ".claude").mkdir()  # claude present, codex absent -> hooks default to claude only
    r = FakeRunner()
    assert cli.main([*full_flags(home), "--voice", "bm_fable", "--speed", "1.2"], r) == 0
    c = cfg(home)
    assert c["server"] == {"port": 5188, "publicUrl": "https://mac.tail1.ts.net:5188"}
    assert c["tts"]["engine"] == "kokoro" and c["tts"]["voice"] == "bm_fable" and c["tts"]["speed"] == 1.2
    assert c["tts"]["model"].endswith("kokoro-v1.0.onnx")
    assert ["tailscale", "serve", "--bg", "--https=5188", "http://127.0.0.1:5188"] in r.calls
    assert r.ran("launchctl", "bootstrap")
    assert (home / "Library" / "LaunchAgents" / "is.rebar.replyline.plist").is_file()
    assert "replyline hook claude prompt" in (home / ".claude" / "settings.json").read_text()
    assert not (home / ".codex" / "hooks.json").exists()


def test_rerun_is_idempotent(home: Path) -> None:
    flags = [*full_flags(home), "--claude", "--codex"]
    cli.main(flags, FakeRunner())
    snap = {p: p.read_text() for p in (home / ".claude" / "settings.json", home / ".codex" / "hooks.json")}
    cli.main(flags, FakeRunner())
    assert {p: p.read_text() for p in snap} == snap
    assert len(list((home / ".claude").glob("settings.json.bak-replyline-*"))) == 0  # file did not exist before


def test_dry_run_changes_nothing(home: Path) -> None:
    (home / ".claude").mkdir()
    r = FakeRunner()
    assert cli.main([*full_flags(home), "--dry-run"], r) == 0
    assert not (home / ".config" / "replyline").exists()
    assert not (home / "Library").exists()
    assert not (home / ".claude" / "settings.json").exists()
    assert r.calls == [["tailscale", "status", "--json"]]  # reads only
    assert "would run: tailscale serve --bg --https=5188" in r.out
    assert "UserPromptSubmit: /r/.venv/bin/replyline hook claude prompt" in r.out


def test_no_tty_missing_kokoro_names_flag(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["setup", "--no-tailscale", "--no-service"], FakeRunner()) == 2
    assert "--download-models" in capsys.readouterr().err


def test_download_models_flag(home: Path) -> None:
    r = FakeRunner()
    assert cli.main(["setup", "--yes", "--download-models", "--no-tailscale", "--no-service"], r) == 0
    urls = [c[-1] for c in r.calls if c[0] == "curl"]
    assert urls == [wizard.KOKORO_URL + "kokoro-v1.0.onnx", wizard.KOKORO_URL + "voices-v1.0.bin"]


def test_missing_ffmpeg_errors(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = FakeRunner()
    del r.tools["ffmpeg"]
    assert cli.main(full_flags(home), r) == 2
    assert "ffmpeg" in capsys.readouterr().err


def test_tailscale_down_names_flags(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = FakeRunner()
    r.respond(["tailscale", "status"], Result(1, "", "not running"))
    assert cli.main(full_flags(home), r) == 2
    assert "--public-url" in capsys.readouterr().err


def test_no_tailscale_with_public_url(home: Path) -> None:
    r = FakeRunner()
    assert cli.main([*full_flags(home), "--no-tailscale", "--public-url", "https://x:1", "--no-service"], r) == 0
    assert cfg(home)["server"]["publicUrl"] == "https://x:1"
    assert not r.ran("tailscale", "serve")


@pytest.fixture
def paid(monkeypatch: pytest.MonkeyPatch) -> dict:
    from replyline import secrets

    store: dict = {}
    monkeypatch.setattr(wizard, "engines", lambda: ["kokoro", "gateway"])
    monkeypatch.setattr(secrets, "set_ref", lambda n, ref: store.update({n: ref}))
    monkeypatch.setattr(secrets, "set_value", lambda n, v: store.update({n: v}) or "keychain")
    return store


def test_paid_engine_without_key_names_flag(home: Path, paid: dict, capsys: pytest.CaptureFixture[str]) -> None:
    flags = ["setup", "--yes", "--engine", "gateway", "--voice", "Puck", "--no-tailscale", "--no-service"]
    assert cli.main(flags, FakeRunner()) == 2
    assert "--key-ref" in capsys.readouterr().err


def test_paid_engine_key_env_and_missing_test_hook(home: Path, paid: dict) -> None:
    r = FakeRunner()
    flags = ["setup", "--yes", "--engine", "gateway", "--voice", "Puck", "--key-env", "AI_GATEWAY_API_KEY"]
    assert cli.main([*flags, "--no-tailscale", "--no-service"], r) == 0
    assert paid == {"gateway": "env:AI_GATEWAY_API_KEY"}
    assert "tts.test is not available" in r.out or "test call" in r.out


def test_unknown_engine(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["setup", "--yes", "--engine", "nope", "--voice", "x"], FakeRunner()) == 2
    assert "unknown engine" in capsys.readouterr().err


def test_uninstall_needs_yes_without_tty(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["uninstall"], FakeRunner()) == 2
    assert "--yes" in capsys.readouterr().err


def test_uninstall(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cli.main([*full_flags(home), "--claude", "--codex"], FakeRunner())
    monkeypatch.setattr(tailscale, "serving", lambda r, port: True)
    r = FakeRunner()
    assert cli.main(["uninstall", "--yes"], r) == 0
    assert ["tailscale", "serve", "--https=5188", "off"] in r.calls
    assert not (home / "Library" / "LaunchAgents" / "is.rebar.replyline.plist").exists()
    assert "replyline hook" not in (home / ".claude" / "settings.json").read_text()
    assert (home / ".config" / "replyline" / "config.json").exists()
    assert cli.main(["uninstall", "--yes", "--purge"], FakeRunner()) == 0
    assert not (home / ".config" / "replyline").exists()
